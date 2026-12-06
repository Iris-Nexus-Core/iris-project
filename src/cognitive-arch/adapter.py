#!/usr/bin/env python3
"""Adapter between the cognitive-architecture formulas (activation.py, surprise.py) and the
existing memory system. READ-ONLY: it reads ai-memory/memory_weights.json, topics_index.json,
the transcripts MANIFEST, SUMMARIES.md and transcripts/relay/*.relay.txt through
jobs/continuity/continuity_common.py and never writes any of them.

What is connected and what is not (2026-11-24, build of call 8d6121ae):
  * connected (read side): the weight store, the topics index, the call MANIFEST (distance),
    SUMMARIES blocks and relay dumps.
  * NOT connected: memory_weight.py render (hot/memory_focus.md -> HOT_START), closeout.py,
    and the live voice loop are unchanged. live_assess() and summary_keep_check() below are
    the seams a future hook would call; with the toggle OFF they return the existing result
    (or None), so wiring them in while OFF would change nothing.
  * the store records no retrievals/uses, so every memory has one use (its 'at') unless an
    entry carries an optional 'anchors' list of ISO times (none do today).

Commands (all print to stdout; the toggle only labels them SHADOW vs ACTIVE):
  adapter.py status
  adapter.py weights [--focus "text"] [--no-threshold]   existing vs activation, per memory
  adapter.py prime "focus text" [-n 8]                   spreading-activation ranking of memories
                                                         and topics (the formal recall trigger)
  adapter.py audit <call8> [--summary-file F] [--prior-blocks 12]
                                                         prediction-error audit of a closed call
"""
import argparse
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import activation as act          # noqa: E402
import surprise as sur            # noqa: E402
import cognitive_arch_toggle as tog  # noqa: E402

CONTINUITY = HERE.parent / "continuity"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_cache = {}


def cc():
    if "cc" not in _cache:
        sys.path.insert(0, str(CONTINUITY))
        _cache["cc"] = _load("continuity_common", CONTINUITY / "continuity_common.py")
    return _cache["cc"]


def mw():
    if "mw" not in _cache:
        cc()
        _cache["mw"] = _load("memory_weight_ro", CONTINUITY / "memory_weight.py")
    return _cache["mw"]


def _dt(s):
    return datetime.fromisoformat(s).astimezone()


# ---------------------------------------------------------------- memories
def memory_cues(entry):
    return act.cues(" ".join(str(entry.get(k) or "") for k in ("topic", "gist", "text", "call_id")))


def use_times(entry):
    """The memory's own time plus any optional anchors (ISO strings)."""
    out = [entry["at"]] + [a for a in (entry.get("anchors") or []) if isinstance(a, str)]
    return [_dt(x) for x in out]


def use_distances(entry, rows, at):
    c = cc()
    ds = []
    for t in use_times(entry):
        days = max(0.0, (at - t).total_seconds() / 86400)
        ds.append(act.distance(c.calls_since(t, rows), days))
    return ds


def i_eff(entry, at):
    days = max(0.0, (at - _dt(entry["importance_at"])).total_seconds() / 86400)
    return act.effective_importance(entry["importance"], days)


def activation_assess(entry, rows, at, S=0.0, use_threshold=True):
    return act.assess_activation(use_distances(entry, rows, at), i_eff(entry, at), S=S,
                                 use_threshold=use_threshold)


def live_assess(entry, rows=None, at=None, S=0.0):
    """Seam for a future memory_weight.py hook. Toggle OFF -> exactly memory_weight.assess()."""
    at = at or cc().now()
    rows = cc().finals() if rows is None else rows
    if not tog.finding_enabled("base_level_activation"):
        return mw().assess(entry, rows, at)
    if not tog.finding_enabled("spreading_activation"):
        S = 0.0
    return activation_assess(entry, rows, at, S=S)


def compare_weights(entries, rows, at, focus_text="", use_threshold=True):
    mcues = {e["id"]: memory_cues(e) for e in entries}
    S = act.spread_all(act.cues(focus_text), mcues) if focus_text else {}
    out = []
    for e in entries:
        old = mw().assess(e, rows, at)
        new = activation_assess(e, rows, at, S=S.get(e["id"], 0.0), use_threshold=use_threshold)
        out.append({"id": e["id"], "old": old, "new": new})
    return out


# ---------------------------------------------------------------- topics (recall trigger)
def topic_cues(t):
    return act.cues(" ".join([t.get("topic") or "", t.get("gist") or "", t.get("key") or "",
                              " ".join(t.get("call_ids") or [])]))


def prime(focus_text, entries, topics, n=8):
    fc = act.cues(focus_text)
    mem = act.primed(fc, {e["id"]: memory_cues(e) for e in entries}, n=n)
    tmap = {f"{i}:{t.get('key')}": topic_cues(t) for i, t in enumerate(topics)}
    top = act.primed(fc, tmap, n=n)
    return {"cues": sorted(fc), "memories": mem,
            "topics": [(k.split(":", 1)[1], s, topics[int(k.split(":", 1)[0])].get("pointers", [])[:1]) for k, s in top]}


# ---------------------------------------------------------------- summaries (prediction error)
def relay_path(call8):
    return cc().TRANSCRIPTS / "relay" / f"{call8}.relay.txt"


def summary_for(call8, blocks):
    """The SUMMARIES block of this call (full block: the one whose header text names it, not the pointer)."""
    cand = [b for b in blocks if b.get("call_id") == call8 and not b["name"].startswith("relay-")]
    cand = cand or [b for b in blocks if b["name"] == f"relay-{call8}"]
    return cand[-1] if cand else None


SPEAKERS_SKIPPED = ("tool", "system")


def prior_texts(blocks, upto_block, k=12):
    idx = blocks.index(upto_block) if upto_block in blocks else len(blocks)
    return [b["text"] for b in blocks[max(0, idx - k):idx]]


def _relay_started(p):
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines()[:5]:
        if ln.startswith("# Started "):
            return ln[len("# Started "):].strip()
    return None


def prior_relays(call8, k=3):
    """Speech text of the k relay dumps that started before this call (conversational baseline)."""
    d = cc().TRANSCRIPTS / "relay"
    me = relay_path(call8)
    t0 = _relay_started(me) if me.exists() else None
    fmt = "%Y-%m-%d %I:%M:%S %p MST"
    try:
        t0 = datetime.strptime(t0, fmt) if t0 else None
    except ValueError:
        t0 = None
    rows = []
    for p in d.glob("*.relay.txt"):
        if p == me:
            continue
        st = _relay_started(p)
        try:
            st = datetime.strptime(st, fmt) if st else None
        except ValueError:
            st = None
        if st and (t0 is None or st < t0):
            rows.append((st, p))
    rows.sort()
    return [" ".join(t for _, w, t in sur.relay_lines(p.read_text(encoding="utf-8", errors="replace"))
                     if w.lower() not in SPEAKERS_SKIPPED) for _, p in rows[-k:]]


def summary_keep_check(call8, summary_text=None, prior_k=12):
    """Seam for a future close-out hook. Toggle OFF -> None (nothing happens)."""
    if not tog.finding_enabled("prediction_error"):
        return None
    return audit_call(call8, summary_text, prior_k)


def audit_call(call8, summary_text=None, prior_k=12, prior_relays_k=3):
    p = relay_path(call8)
    if not p.exists():
        raise SystemExit(f"REFUSED: no relay dump {p}")
    lines = [f"{who}: {txt}" for _, who, txt in sur.relay_lines(p.read_text(encoding="utf-8"))
             if who.lower() not in SPEAKERS_SKIPPED]
    blocks = cc().summary_blocks()
    blk = summary_for(call8, blocks)
    if summary_text is None:
        if blk is None:
            raise SystemExit(f"REFUSED: no SUMMARIES block for {call8}; pass --summary-file")
        summary_text = blk["text"]
    pri = prior_texts(blocks, blk, prior_k)
    rel = prior_relays(call8, prior_relays_k)
    res = sur.audit(lines, pri + rel, summary_text)
    res["call8"], res["relay"], res["prior_blocks"], res["prior_relays"] = call8, str(p), len(pri), len(rel)
    return res


# ---------------------------------------------------------------- CLI
def _mode(f):
    return "ACTIVE" if tog.finding_enabled(f) else "SHADOW (toggle off; nothing live uses this)"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    s = sub.add_parser("weights"); s.add_argument("--focus", default=""); s.add_argument("--no-threshold", action="store_true")
    s = sub.add_parser("prime"); s.add_argument("text"); s.add_argument("-n", type=int, default=8)
    s = sub.add_parser("audit"); s.add_argument("call8"); s.add_argument("--summary-file"); s.add_argument("--prior-blocks", type=int, default=12)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(tog.status(), indent=1)); return 0
    if a.cmd == "weights":
        print(f"# base-level activation: {_mode('base_level_activation')}; spreading: {_mode('spreading_activation')}")
        c = cc(); at = c.now(); rows = c.finals(); es = mw().load()["entries"]
        for r in compare_weights(es, rows, at, a.focus, not a.no_threshold):
            o, n = r["old"], r["new"]
            print(f"- {r['id']}: existing D {o['D']} steps {o['steps']} weight {o['weight']} | activation uses {n['uses']} "
                  f"B {n['B']} S {n['S']} A {n['A']} D_eff {n['D_eff']} steps {n['steps']} weight {n['weight']}"
                  + (" [held by threshold]" if n["held_by_threshold"] else ""))
        return 0
    if a.cmd == "prime":
        print(f"# spreading activation (recall trigger): {_mode('spreading_activation')}")
        es = mw().load()["entries"]
        tp = c_topics = []
        if cc().TOPICS.exists():
            c_topics = json.loads(cc().TOPICS.read_text(encoding="utf-8")).get("entries", [])
        r = prime(a.text, es, c_topics, a.n)
        print("cues:", " ".join(r["cues"]))
        print("memories:"); [print(f"  {k}  S={s}") for k, s in r["memories"]]
        print("topics:"); [print(f"  {k}  S={s}  {p[0] if p else ''}") for k, s, p in r["topics"]]
        return 0
    if a.cmd == "audit":
        print(f"# prediction error (summary keep check): {_mode('prediction_error')}")
        st = Path(a.summary_file).read_text(encoding="utf-8") if a.summary_file else None
        r = audit_call(a.call8, st, a.prior_blocks)
        print(f"call {r['call8']}: {r['scored']} lines scored against {r['prior_blocks']} prior SUMMARIES blocks + {r['prior_relays']} prior relay dumps; "
              f"must-keep {len(r['kept'])}; covered {r['coverage']:.0%}")
        for k in r["kept"]:
            flag = "MISSING" if k in r["missing"] else "kept   "
            print(f"  {flag} z={k['error_z']:+.2f} nov={k['novelty']:.2f} mk={k['markers']}  {k['text'][:150]}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
