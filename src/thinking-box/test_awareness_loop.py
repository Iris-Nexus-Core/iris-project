#!/usr/bin/env python3
"""Synthetic tests for awareness_loop.py (2026-11-25). No real state, journal or config is touched."""
import sys, tempfile, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import triage, awareness_loop as aw

class Clock:
    def __init__(self): self.t = 1_800_000_000.0
    def __call__(self): return self.t

def P(**kw):
    p = aw.normalize({"awareness_loop_enabled": True, "awareness_live_words": False}); p.update(kw); return p

def turn(k, side, text, t): return {"key": k, "side": side, "text": text, "t": t}

def mk(tmp, **kw):
    c = Clock(); a = aw.Awareness(triage.tokens, Path(tmp) / "awareness.json", None, clock=c); a.p = P(**kw); return a, c

R = []
def check(name, cond, info=""):
    R.append((name, bool(cond))); print(("PASS" if cond else "FAIL"), name, info)

with tempfile.TemporaryDirectory() as tmp:
    # 1. anchor selection: newest Drayden turn + newest Iris reply
    a, c = mk(tmp)
    turns = [turn("k4", "drayden (relayed by the call agent)", "the heartbeat loop needs presence anchoring", 4),
             turn("k3", "iris", "the garden tomatoes need water tonight", 3),
             turn("k2", "drayden (relayed by the call agent)", "garden tomatoes water schedule", 2),
             turn("k1", "iris", "older reply about fishing", 1)]
    a.observe_window(turns)
    check("anchor = newest exchange", a.anchor["keys"] == ["k4", "k3"] and "heartbeat" in a.anchor["terms"], a.anchor["terms"])

    # 2. one-hop drift: every normal step is exactly one association from an anchor term
    a, c = mk(tmp, awareness_dive_cooldown_steps=10**6)  # dives off for this check
    rich = ["heartbeat loop presence anchor rhythm pulse", "heartbeat pulse rhythm timing beat",
            "loop presence anchor drift association", "heartbeat rhythm pulse presence loop",
            "anchor presence drift loop heartbeat"]
    ts = [turn(f"r{i}", "iris" if i % 2 else "drayden", x, 10 - i) for i, x in enumerate(rich)]
    ts.insert(0, turn("rD", "drayden", "heartbeat presence loop", 20)); ts.insert(1, turn("rI", "iris", "heartbeat anchor", 19))
    a.observe_window(ts)
    rows = [a.step() for _ in range(6)]
    ok = all(r and r["depth"] == 1 and r["path"][0] in a.anchor["terms"] and r["path"][1] in a.graph[r["path"][0]] for r in rows)
    check("one-hop drift from anchor", ok, [r["path"] for r in rows])
    check("not locked to one seed term", len({r["path"][0] for r in rows}) >= 2, {r["path"][0] for r in rows})

    # 3. rich surface stays at one hop even with dives allowed
    a2, c2 = mk(tmp, awareness_thin_min_novelty=0.0)
    a2.observe_window(ts); rr = [a2.step() for _ in range(5)]
    check("rich surface stays one hop", all(r["depth"] == 1 and not r["dive"] for r in rr), [(r["path"], r["candidates"], r["strength"]) for r in rr])

    # 4. thin surface -> dive 2-3 deep, then back to the one-hop ring; cooldown blocks immediate re-dive
    a3, c3 = mk(tmp, awareness_dive_cooldown_steps=3)
    thin = [turn("tD", "drayden", "lighthouse", 30), turn("tI", "iris", "lighthouse", 29),
            turn("t1", "x", "lighthouse keeper", 5), turn("t2", "x", "keeper lantern", 4),
            turn("t3", "x", "lantern brass", 3), turn("t4", "x", "brass bell", 2)]
    a3.observe_window(thin)
    r1 = a3.step(); r2 = a3.step()
    check("thin surface dives 2-3 deep", r1["dive"] and 2 <= r1["depth"] <= 3 and r1["path"][0] == "lighthouse", r1["path"])
    check("next step returns to one-hop ring (cooldown)", r2["depth"] == 1 and r2["path"][0] == "lighthouse" and not r2["dive"], r2["path"])
    check("dive recorded", a3.last_dive and a3.last_dive["depth"] == r1["depth"] and a3.dives == 1)
    for _ in range(3): a3.step()
    check("depth never exceeds 3", all(r["depth"] <= 3 for r in a3.chain))

    # 5. decay of an abandoned thread; sustained weight for a continuing subject; re-spike on a rhyme
    a4, c4 = mk(tmp, awareness_half_life_seconds=60.0)
    a4.set_anchor("garden tomatoes watering schedule tonight")
    t_garden = next(t for t in a4.threads if t["active"])
    for _ in range(5):  # same subject keeps coming: fed, no decay
        c4.t += 60; a4.decay(); a4.set_anchor("garden tomatoes watering again tomorrow")
    check("continuing subject keeps full weight", abs(t_garden["weight"] - 1.0) < 1e-9 and len(a4.threads) == 1, t_garden["weight"])
    c4.t += 1; a4.set_anchor("heartbeat loop presence rhythm")  # context drifts elsewhere
    c4.t += 120; a4.decay()
    check("abandoned thread decays (2 half-lives -> ~0.25)", 0.2 < t_garden["weight"] < 0.3 and not t_garden["active"], round(t_garden["weight"], 3))
    t_new = next(t for t in a4.threads if t["active"])
    check("new active thread held at 1.0", t_new["weight"] == 1.0)
    hit = a4.rhyme(triage.tokens("I should water the tomato plants"), "test")  # 'tomato' ~ 'tomatoes' by stem
    check("re-spike on a rhyme", t_garden["id"] in hit and t_garden["weight"] == a4.p["awareness_spike_level"], t_garden["weight"])
    check("re-spike cooldown", a4.rhyme(["tomatoes"], "test") == [])
    c4.t += 600; a4.decay()
    check("hum fades again after spike, pruned below floor", t_garden not in a4.threads)
    a4.set_anchor("back to the garden tomatoes and watering")
    check("anchor clearly continuing an old thread reactivates or restarts it", next(t for t in a4.threads if t["active"])["weight"] == 1.0)
    # bounded
    for i in range(40): c4.t += 1; a4.set_anchor(f"topic{i}a topic{i}b topic{i}c")
    check("threads bounded", len(a4.threads) <= a4.p["awareness_max_threads"], len(a4.threads))
    # persistence round-trip
    a4.write(force=True); d = json.loads((Path(tmp) / "awareness.json").read_text())
    b = aw.Awareness(triage.tokens, Path(tmp) / "awareness.json", None, clock=c4); b.p = a4.p; b.load()
    check("awareness.json round-trips threads", len(b.threads) == len(a4.threads) and d["schema"] == aw.SCHEMA)
    check("thought text is first person", all(" I " in (" " + r["thought"]) for r in a3.chain), a3.chain[0]["thought"])

with tempfile.TemporaryDirectory() as tmp:
    # 6. dive memory and path novelty (Iris's rule, 9:26 AM MST)
    check("default cooldown is 20 steps", aw.DEFAULTS["awareness_dive_cooldown_steps"] == 20)
    a5, c5 = mk(tmp, awareness_dive_cooldown_steps=0, awareness_dive_term_memory_seconds=300.0)
    g = [turn("gD", "drayden", "lighthouse", 30), turn("gI", "iris", "lighthouse", 29),
         turn("g1", "x", "lighthouse keeper", 9), turn("g2", "x", "keeper lantern", 8), turn("g3", "x", "lantern brass", 7),
         turn("g4", "x", "lighthouse harbor", 6), turn("g5", "x", "harbor gulls", 5), turn("g6", "x", "gulls cliffs", 4)]
    a5.observe_window(g)
    d1 = a5.step()
    rows = []
    for _ in range(8):
        c5.t += 1; rows.append(a5.step())
    check("term memory: dived term does not dive again within 300 s", d1["dive"] and not any(r["dive"] for r in rows),
          [d1["path"]] + [r["path"] for r in rows[:2]])
    c5.t += 301; d2 = a5.step()
    check("after 300 s it may dive again, along a NEW first hop", d2["dive"] and d2["path"][1] != d1["path"][1], (d1["path"], d2["path"]))
    c5.t += 301; d3 = a5.step()
    check("all paths from the thin term spent -> plain one-hop step", not d3["dive"] and d3["depth"] == 1, d3["path"])
    a5.observe_window([turn("gD2", "drayden", "lighthouse again", 40)] + g[1:])  # new exchange
    c5.t += 1; d4 = a5.step()
    check("new anchor clears dive memory", d4["dive"] and a5.dived_paths == {("lighthouse", d4["path"][1])}, d4["path"])
    a6, c6 = mk(tmp, awareness_dive_cooldown_steps=0, awareness_dive_term_memory_seconds=1.0, awareness_dive_path_novelty=False)
    a6.observe_window(g); e1 = a6.step(); c6.t += 2; a6.step(); c6.t += 1; e2 = a6.step()  # one step between: cooldown counts steps
    check("path novelty off -> same path may repeat once term memory expires", e1["dive"] and e2["dive"], (e1["path"], e2["path"]))
    a7, c7 = mk(tmp)  # defaults: cooldown 20
    a7.observe_window(thin); f1 = a7.step(); fr = []
    for _ in range(25):
        c7.t += 1; fr.append(a7.step())
    check("defaults: at most one dive per anchor term inside 300 s", f1["dive"] and sum(r["dive"] for r in fr) == 0)

print(f"{sum(ok for _, ok in R)}/{len(R)} passed")
sys.exit(0 if all(ok for _, ok in R) else 1)
