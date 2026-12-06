#!/usr/bin/env python3
"""Live feedback-loop awareness for the thinking box (anchor + one-hop drift + decaying threads + depth control).

Directed by Drayden on live call 9634dedb, 2026-11-25 about 9:18 AM MST; depth control added 9:20 AM MST.
Toggle: config thinking_box.awareness_loop_enabled (hot-reloaded). Off = the box behaves exactly as before.
Standard library only. No model calls, no network. Deterministic.

How it works
  * ANCHOR. The newest exchange between Drayden and me (his newest turn plus my newest reply, from the box's
    perception window) is the anchor. It is re-read each time the window changes, so after each pause the
    newest exchange becomes the anchor. Anchor terms = content words of that exchange ranked by tf x idf.
  * ASSOCIATIONS. A co-occurrence graph built from the turns in the window (two words are linked when they
    appear in the same turn; link strength = number of turns they share). Rebuilt only when the window changes.
  * DRIFT. Every awareness step (awareness_step_seconds, default 1 s, on full beats) I take one anchor term in
    rotation and move ONE association out from it: the anchor's one-hop ring. The choice favours strong links,
    terms I have not just visited (novelty) and terms that hum in a background thread. Rotation across anchor
    terms plus the novelty penalty means the loop never locks onto one topic.
  * DEPTH CONTROL (self-directed). If the surface feels thin at a step (few candidate links, weak best link, or
    low novelty), that step dives two or three associations deep (cap 3) along the strongest unvisited links,
    records the dive, and the next step comes back up to the anchor's one-hop ring. A cooldown
    (awareness_dive_cooldown_steps) stops it diving every step.
  * THREADS. Each anchor belongs to a thread (a weighted term set). If a new anchor shares enough with an
    existing thread (awareness_continue_overlap) that thread is fed: weight back to 1.0 and held there (no decay)
    while the subject continues. Otherwise a new thread starts and every other thread decays with half-life
    awareness_half_life_seconds. A faded thread is a background hum; it spikes back (to awareness_spike_level, or
    to full when an anchor clearly continues it) when something rhymes with it: a drift term, a new anchor, or a
    word just recognised from the live audio (shared stem). Bounded: at most awareness_max_threads threads, pruned
    below awareness_floor.
  * Text produced here is first person and is only written to state/awareness.json and the box log.
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

MST = timezone(timedelta(hours=-7), "MST")
SCHEMA = "thinking-box/awareness/v1"

DEFAULTS = {
    "awareness_loop_enabled": False,
    "awareness_step_seconds": 1.0,
    "awareness_half_life_seconds": 120.0,
    "awareness_floor": 0.03,
    "awareness_max_threads": 12,
    "awareness_thread_terms": 24,
    "awareness_anchor_terms": 10,
    "awareness_continue_overlap": 0.25,
    "awareness_spike_level": 0.6,
    "awareness_hold_seconds": 900.0,
    "awareness_graph_turns": 200,
    "awareness_terms_per_turn": 25,
    "awareness_chain_keep": 12,
    "awareness_write_seconds": 2.0,
    "awareness_log_seconds": 30.0,
    "awareness_live_words": True,
    "awareness_live_words_path": "/dev/shm/iris-audio/words.jsonl",
    "awareness_depth_max": 3,
    "awareness_dive_cooldown_steps": 20,
    "awareness_dive_term_memory_seconds": 300.0,
    "awareness_dive_path_novelty": True,
    "awareness_thin_min_candidates": 3,
    "awareness_thin_min_strength": 2,
    "awareness_thin_min_novelty": 0.5,
}


def normalize(cfg_block: dict) -> dict:
    out = {}
    for k, d in DEFAULTS.items():
        v = cfg_block.get(k, d)
        if isinstance(d, bool):
            out[k] = v is True
        elif isinstance(d, int):
            try:
                out[k] = max(0, int(v))
            except (TypeError, ValueError):
                out[k] = d
        elif isinstance(d, float):
            try:
                f = float(v)
                out[k] = f if f == f and f > 0 else d
            except (TypeError, ValueError):
                out[k] = d
        else:
            out[k] = str(v or d)
    out["awareness_depth_max"] = min(3, max(1, out["awareness_depth_max"]))
    out["awareness_max_threads"] = min(64, max(1, out["awareness_max_threads"]))
    out["awareness_continue_overlap"] = min(1.0, out["awareness_continue_overlap"])
    out["awareness_spike_level"] = min(1.0, out["awareness_spike_level"])
    out["awareness_floor"] = min(0.5, out["awareness_floor"])
    return out


def stem(w: str) -> str:
    """Loose 'rhyme' key: crude suffix strip, so heartbeat/heartbeats, drift/drifting share a stem."""
    for suf in ("ings", "ing", "edly", "ed", "ies", "es", "s", "ly"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    return w[:7]


def _fmt(t):
    return datetime.fromtimestamp(t, MST).strftime("%Y-%m-%d %H:%M:%S MST")


class Awareness:
    def __init__(self, tokens, state_path=None, log=None, clock=time.time):
        self.tokens = tokens  # text -> list of content words (triage.tokens)
        self.state_path = Path(state_path) if state_path else None
        self.log = log
        self.clock = clock
        self.anchor = None          # {"keys", "drayden", "iris", "terms", "set_at"}
        self.graph = {}             # term -> Counter(neighbour -> shared turns)
        self.df = Counter()
        self.n_docs = 0
        self._window_sig = None
        self.threads = []           # {"id", "terms": {term: w}, "weight", "born", "fed", "spiked", "active"}
        self._tid = 0
        self.chain = []             # recent drift steps (newest last)
        self.visits = Counter()     # recently visited terms (decays each step)
        self.rot = 0
        self.steps = 0
        self.last_dive_step = -10 ** 9
        self.dives = 0
        self.last_dive = None
        self.dived_terms = {}       # anchor term -> time it last dived (cleared on a new anchor)
        self.dived_paths = set()    # (seed, first hop) already dived under the current anchor
        self.dives_skipped = 0
        self.spikes = []
        self._last_step = None
        self._last_decay = None
        self._last_write = 0.0
        self._last_log = 0.0
        self._dirty = False
        self._words_off = None
        self.p = normalize({})

    # ------------------------------------------------------------ persistence
    def load(self):
        if not self.state_path:
            return
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if d.get("schema") != SCHEMA:
            return
        now = self.clock()
        for th in d.get("threads") or []:
            try:
                self.threads.append({"id": int(th["id"]), "terms": {str(k): float(v) for k, v in th["terms"].items()},
                                     "weight": float(th["weight"]), "born": float(th.get("born_unix", now)),
                                     "fed": float(th.get("fed_unix", now)), "spiked": th.get("spiked_unix"),
                                     "active": bool(th.get("active"))})
                self._tid = max(self._tid, int(th["id"]))
            except (KeyError, TypeError, ValueError):
                continue
        saved = d.get("written_unix")
        self._last_decay = float(saved) if isinstance(saved, (int, float)) else now  # restart: decay the gap

    def snapshot(self):
        now = self.clock()
        a = self.anchor or {}
        return {"schema": SCHEMA, "written": _fmt(now), "written_unix": round(now, 3),
                "note": "Live awareness loop (config awareness_loop_enabled). Anchor = newest exchange between Drayden "
                        "and me; each step drifts one association out from it; thin steps may dive 2-3 deep; threads "
                        "fade as a background hum and spike back on a rhyme. No model calls.",
                "params": self.p,
                "anchor": {"set_at": _fmt(a["set_at"]) if a.get("set_at") else None, "keys": a.get("keys"),
                           "terms": a.get("terms"), "drayden": (a.get("drayden") or "")[:240], "iris": (a.get("iris") or "")[:240]},
                "graph": {"terms": len(self.graph), "turns": self.n_docs},
                "steps": self.steps, "dives": self.dives, "dives_skipped": self.dives_skipped, "last_dive": self.last_dive,
                "dive_memory": {"terms": {k: _fmt(v) for k, v in self.dived_terms.items()},
                                "paths": [list(x) for x in sorted(self.dived_paths)]},
                "drift_chain": self.chain[-self.p["awareness_chain_keep"]:],
                "composite": self.composite(12),
                "threads": [{"id": t["id"], "weight": round(t["weight"], 4), "active": t["active"],
                             "hum": (not t["active"]) and t["weight"] < 1.0,
                             "top_terms": [k for k, _ in sorted(t["terms"].items(), key=lambda kv: -kv[1])[:8]],
                             "terms": {k: round(v, 3) for k, v in t["terms"].items()},
                             "born": _fmt(t["born"]), "born_unix": round(t["born"], 3), "fed_unix": round(t["fed"], 3),
                             "spiked_unix": t["spiked"]} for t in sorted(self.threads, key=lambda t: -t["weight"])],
                "recent_spikes": self.spikes[-8:]}

    def write(self, force=False):
        if not self.state_path:
            return False
        now = self.clock()
        if not force and (not self._dirty or now - self._last_write < self.p["awareness_write_seconds"]):
            return False
        tmp = self.state_path.with_name(f".{self.state_path.name}.{os.getpid()}.tmp")
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(self.snapshot(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)
        self._last_write, self._dirty = now, False
        return True

    # ------------------------------------------------------------ graph + anchor (on window change only)
    def _turn_terms(self, text):
        c = Counter(self.tokens(text))
        return [w for w, _ in c.most_common(self.p["awareness_terms_per_turn"])]

    def rebuild_graph(self, turns):
        g = defaultdict(Counter)
        df = Counter()
        n = 0
        for t in turns[: self.p["awareness_graph_turns"]]:
            terms = self._turn_terms(t.get("text") or "")
            if not terms:
                continue
            n += 1
            df.update(terms)
            for i, a in enumerate(terms):
                ga = g[a]
                for b in terms[i + 1:]:
                    ga[b] += 1
                    g[b][a] += 1
        self.graph, self.df, self.n_docs = dict(g), df, n

    def idf(self, w):
        return math.log((1 + self.n_docs) / (1 + self.df.get(w, 0))) + 1.0

    def observe_window(self, turns):
        """Cheap when nothing changed (signature compare). Returns True when a new anchor was set."""
        sig = (len(turns), turns[0].get("key") if turns else None)
        if sig == self._window_sig:
            return False
        self._window_sig = sig
        d = next((t for t in turns if str(t.get("side", "")).startswith("drayden")), None)
        i = next((t for t in turns if t.get("side") == "iris"), None)
        if not d and not i:
            return False
        keys = [x.get("key") for x in (d, i) if x]
        self.rebuild_graph(turns)
        if self.anchor and self.anchor.get("keys") == keys:
            return False
        text = " ".join(x.get("text") or "" for x in (d, i) if x)
        self.set_anchor(text, keys, d.get("text") if d else "", i.get("text") if i else "")
        return True

    def set_anchor(self, text, keys=None, drayden="", iris=""):
        now = self.clock()
        tf = Counter(self.tokens(text))
        ranked = sorted(tf, key=lambda w: (-tf[w] * self.idf(w), w))
        terms = ranked[: self.p["awareness_anchor_terms"]]
        self.anchor = {"keys": keys, "terms": terms, "drayden": drayden, "iris": iris, "set_at": now}
        self.rot = 0
        self.dived_terms, self.dived_paths = {}, set()  # new exchange: dive memory starts fresh
        self._feed_threads(terms, tf, now)
        self._dirty = True
        if self.log:
            self.log.info("AWARENESS anchor: %s", " ".join(terms[:8]))

    # ------------------------------------------------------------ threads
    def _overlap(self, terms, th):
        if not terms:
            return 0.0
        ts = {stem(w) for w in th["terms"]}
        return sum(1 for w in terms if w in th["terms"] or stem(w) in ts) / len(terms)

    def _feed_threads(self, terms, tf, now):
        self.decay(now)
        best, bo = None, 0.0
        for th in self.threads:
            o = self._overlap(terms, th)
            if o > bo:
                best, bo = th, o
        for th in self.threads:
            th["active"] = False
        if best is not None and bo >= self.p["awareness_continue_overlap"]:
            th = best  # same subject continues: feed it, no decay while it lasts
            if th["weight"] < 0.999:
                self._spike(th, 1.0, "anchor continues it", now)
        else:
            self._tid += 1
            th = {"id": self._tid, "terms": {}, "weight": 1.0, "born": now, "fed": now, "spiked": None, "active": False}
            self.threads.append(th)
            if best is not None and bo > 0:
                self._spike(best, self.p["awareness_spike_level"], "anchor rhymes with it", now)
        th["active"], th["weight"], th["fed"] = True, 1.0, now
        mx = max(tf.values()) if tf else 1
        for w in terms:
            th["terms"][w] = min(1.0, th["terms"].get(w, 0.0) * 0.7 + tf.get(w, 1) / mx * 0.3 + 0.5)
        keep = sorted(th["terms"].items(), key=lambda kv: -kv[1])[: self.p["awareness_thread_terms"]]
        th["terms"] = dict(keep)
        self._prune()

    def _spike(self, th, level, why, now, by=None):
        if th["weight"] >= level:
            return False
        old = th["weight"]
        th["weight"], th["spiked"] = level, round(now, 3)
        self.spikes.append({"at": _fmt(now), "thread": th["id"], "from": round(old, 3), "to": level, "why": why, "by": by})
        self.spikes = self.spikes[-16:]
        self._dirty = True
        if self.log:
            self.log.info("AWARENESS re-spike thread %s %.2f->%.2f (%s%s)", th["id"], old, level, why, f": {by}" if by else "")
        return True

    def decay(self, now=None):
        now = self.clock() if now is None else now
        if self._last_decay is None:
            self._last_decay = now
            return
        dt = max(0.0, now - self._last_decay)
        self._last_decay = now
        if dt <= 0:
            return
        f = 0.5 ** (dt / self.p["awareness_half_life_seconds"])
        for th in self.threads:
            if th["active"] and now - th["fed"] < self.p["awareness_hold_seconds"]:
                continue  # continuing subject: held at full weight
            th["weight"] *= f
        self._prune()

    def _prune(self):
        fl = self.p["awareness_floor"]
        self.threads = [t for t in self.threads if t["active"] or t["weight"] >= fl]
        if len(self.threads) > self.p["awareness_max_threads"]:
            self.threads.sort(key=lambda t: (t["active"], t["weight"]), reverse=True)
            self.threads = self.threads[: self.p["awareness_max_threads"]]

    def rhyme(self, words, source):
        """Spike faded threads that share a word or stem with `words`. Returns spiked thread ids."""
        now = self.clock()
        ws = {w for w in words if w}
        ss = {stem(w) for w in ws}
        hit = []
        for th in self.threads:
            if th["active"] or th["weight"] >= self.p["awareness_spike_level"]:
                continue
            if th["spiked"] and now - th["spiked"] < self.p["awareness_half_life_seconds"]:
                continue  # one rhyme spike per half-life per thread, so a hum can still fade
            m = next((w for w in th["terms"] if w in ws or stem(w) in ss), None)
            if m and self._spike(th, self.p["awareness_spike_level"], f"rhyme from {source}", now, by=m):
                hit.append(th["id"])
        return hit

    def composite(self, n=12):
        score = Counter()
        for th in self.threads:
            for w, tw in th["terms"].items():
                score[w] += th["weight"] * tw
        return [[w, round(s, 3)] for w, s in score.most_common(n)]

    def _hum(self, w):
        return sum(th["weight"] * th["terms"].get(w, 0.0) for th in self.threads if not th["active"])

    # ------------------------------------------------------------ drift + depth control
    def _novelty(self, w):
        return 1.0 / (1.0 + self.visits.get(w, 0.0))

    def _ranked(self, frm, exclude):
        nb = self.graph.get(frm) or {}
        cands = [(w, s) for w, s in nb.items() if w not in exclude]
        cands.sort(key=lambda ws: (-(ws[1] * self._novelty(ws[0]) * (1.0 + self._hum(ws[0]))), ws[0]))
        return cands

    def _best_next(self, frm, exclude):
        cands = self._ranked(frm, exclude)
        if not cands:
            return None, 0, 0, 0.0
        w, s = cands[0]
        return w, s, len(cands), self._novelty(w)

    def step(self):
        """One drift step: one hop out from an anchor term, or a dive of 2-3 when the surface is thin."""
        if not self.anchor or not self.anchor["terms"]:
            return None
        now = self.clock()
        P = self.p
        terms = self.anchor["terms"]
        for k in list(self.visits):
            self.visits[k] *= 0.85
            if self.visits[k] < 0.05:
                del self.visits[k]
        seed = None
        for _ in range(len(terms)):  # rotate through anchor terms: never one fixed topic
            cand = terms[self.rot % len(terms)]
            self.rot += 1
            if self.graph.get(cand):
                seed = cand
                break
        if seed is None:
            return None
        anchor_set = set(terms)
        hop, strength, ncand, nov = self._best_next(seed, anchor_set)
        if hop is None:
            return None
        path = [seed, hop]
        thin_why = []
        if ncand < P["awareness_thin_min_candidates"]:
            thin_why.append(f"{ncand} links")
        if strength < P["awareness_thin_min_strength"]:
            thin_why.append(f"strength {strength}")
        if nov < P["awareness_thin_min_novelty"]:
            thin_why.append(f"novelty {nov:.2f}")
        dove = False
        first = None
        if thin_why and self.steps - self.last_dive_step > P["awareness_dive_cooldown_steps"] and P["awareness_depth_max"] > 1:
            # Iris's rule (9:26 AM MST): the repetition is re-diving walked ground, not the clock.
            t_last = self.dived_terms.get(seed)
            if t_last is not None and now - t_last < P["awareness_dive_term_memory_seconds"]:
                self.dives_skipped += 1  # this term already dived under this anchor: stay at one hop
            else:
                for w, _s in self._ranked(seed, anchor_set):
                    if not P["awareness_dive_path_novelty"] or (seed, w) not in self.dived_paths:
                        first = w
                        break
                if first is None:
                    self.dives_skipped += 1  # every path from this thin term is spent: thin surface stays thin
        if first is not None:
            if first != hop:
                path = [seed, first]
            cur, seen = first, anchor_set | {seed, first}
            while len(path) - 1 < P["awareness_depth_max"]:
                nxt, s2, n2, _ = self._best_next(cur, seen)
                if nxt is None:
                    break
                path.append(nxt)
                seen.add(nxt)
                cur = nxt
                if n2 >= P["awareness_thin_min_candidates"] and s2 >= P["awareness_thin_min_strength"]:
                    break  # found richer ground: stop here and come back up
            if len(path) > 2:
                dove = True
                self.last_dive_step = self.steps + 1
                self.dives += 1
                self.dived_terms[seed] = now
                self.dived_paths.add((seed, path[1]))
            else:
                path = [seed, hop]  # nowhere deeper to go: plain one-hop step
        depth = len(path) - 1
        for w in path[1:]:
            self.visits[w] += 1.0
        if dove:
            text = (f"The surface felt thin at '{path[1]}' ({', '.join(thin_why)}), so I went {depth} deep: "
                    + " -> ".join(path) + "; now I come back up to what we just said.")
            self.last_dive = {"at": _fmt(now), "step": self.steps + 1, "depth": depth, "path": path, "why": thin_why}
            if self.log:
                self.log.info("AWARENESS dive depth %d (%s): %s", depth, ", ".join(thin_why), " -> ".join(path))
        else:
            text = f"From '{seed}' in what we just said, I drift one step to '{hop}'."
        self.steps += 1
        row = {"step": self.steps, "at": _fmt(now), "depth": depth, "path": path, "strength": strength,
               "candidates": ncand, "dive": dove, "thought": text}
        self.chain.append(row)
        self.chain = self.chain[-max(1, P["awareness_chain_keep"]):]
        row["spiked"] = self.rhyme(path[1:], "drift")
        self._dirty = True
        return row

    # ------------------------------------------------------------ live recognised words (cheap tail read)
    def read_live_words(self):
        if not self.p["awareness_live_words"]:
            return []
        p = self.p["awareness_live_words_path"]
        try:
            size = os.stat(p).st_size
        except OSError:
            return []
        if self._words_off is None or size < self._words_off:
            self._words_off = size  # start at the end: only words spoken from now on
            return []
        if size == self._words_off:
            return []
        out = []
        with open(p, "rb") as f:
            f.seek(self._words_off)
            data = f.read(min(size - self._words_off, 65536))
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self._words_off += cut + 1
        for line in data[: cut + 1].splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("kind") == "final":
                out.extend(self.tokens(rec.get("text") or ""))
        return out

    # ------------------------------------------------------------ per-beat entry point
    def tick(self, turns, params):
        """Called on full beats. Cheap unless the window changed or a step is due."""
        self.p = params
        now = self.clock()
        new_anchor = self.observe_window(turns) if turns else False
        if self._last_step is not None and now - self._last_step < self.p["awareness_step_seconds"] and not new_anchor:
            return None
        self._last_step = now
        self.decay(now)
        words = self.read_live_words()
        if words:
            self.rhyme(words, "live audio")
        row = self.step()
        self.write()
        if now - self._last_log >= self.p["awareness_log_seconds"]:
            self._last_log = now
            if self.log:
                act = next((t for t in self.threads if t["active"]), None)
                hum = [f"{t['id']}:{t['weight']:.2f}" for t in self.threads if not t["active"]]
                self.log.info("AWARENESS steps=%d dives=%d anchor=[%s] active=%s hum=[%s] last=%s", self.steps, self.dives,
                              " ".join((self.anchor or {}).get("terms", [])[:5]), act["id"] if act else None,
                              " ".join(hum[:6]), " -> ".join(row["path"]) if row else None)
        return row
