#!/usr/bin/env python3
"""ACT-R activation for Iris's memory weighting: Findings 1 and 3 of the Cognitive
architecture findings (research/Iris_Build_Wish_List.md), approved for build by Drayden
on voice call 8d6121ae, 2026-11-24 about 10:00 PM MST. Pure functions; no I/O.

ENHANCEMENT, NOT REPLACEMENT. The existing weighting in jobs/continuity/memory_weight.py
is kept: distance D (calls/3 + days/7), the 90-day importance half-life, and the steps from
focus (0 verbatim, 1 gist, 2 topic tag, 3 pointer only) with the HIGH/MID importance override.
The activation formula is slotted in as the method that computes the weight.

Finding 1, base-level activation (ACT-R):
    B      = ln( sum_j (D_j + 1) ** -d )          one term per use/anchor j of the memory;
                                                  D_j = the existing distance of that use
    d      = DECAY (ACT-R default 0.5): the smooth power-law decay; frequency (more terms)
             and recency (smaller D_j) both raise B.
    D_eff  = exp(-(B + S) / d) - 1, floored at 0  activation turned back into a distance
    weight = (1 + IMPORTANCE_GAIN * I_eff) / (1 + D_eff)
    A      = ln(weight) = ln(1 + GAIN * I_eff) + (B + S) / d      total activation
    steps  = the existing rule applied to D_eff (unchanged thresholds and override)
    threshold: if A < TAU the memory is below the retrieval threshold and is held at
             pointer only (step 3), unless I_eff >= HIGH (the existing HIGH override wins).
  Parity: with one use and no spreading (S = 0), D_eff == D for any d, so steps and weight
  equal memory_weight.assess() exactly. Today every stored memory has one use (its 'at'),
  so the ranking only changes when a memory gets more anchors/uses or spreading is applied.
  Extra anchors are the LEAD PRIORITY shape (several anchors per call, not one fading
  thread): each anchor adds a term to the sum, so recall has several points of entry.

Finding 3, spreading activation (ACT-R), the formal version of the call-layer recall trigger:
    S_i    = sum_{j in focus cues} W_j * S_ji,   W_j = W_TOTAL / n_cues
    S_ji   = max(0, S_MAX - ln(fan_j))   if cue j is associated with memory i, else 0
    fan_j  = how many memories/topics cue j is associated with (a cue linked to everything
             spreads almost nothing; a rare cue spreads strongly)
  Cues are content words (and call ids) from whatever is in focus: the current turn, or the
  memories already in focus (cross-linking: a focused memory primes its relatives).

Deferred and NOT built here (no build without a talk first): Finding 2 top-down weight,
4 Soar chunking, 5 episodic/semantic split, 6 appraisal emotion, 8 precision weighting,
9 Seth framing, 10 global workspace.
"""
import math
import re

# Mirrors of jobs/continuity/memory_weight.py (parity is checked by tests/test_cognitive_arch.py).
CALL_SCALE = 3.0
DAY_SCALE = 7.0
HALF_LIFE_DAYS = 90.0
HIGH, MID = 0.7, 0.4
IMPORTANCE_GAIN = 2.0
LABELS = {0: "verbatim", 1: "gist", 2: "topic tag", 3: "pointer only"}

# ACT-R parameters.
DECAY = 0.5                       # d; ACT-R's conventional default
TAU = -math.log(5.0)              # retrieval threshold on A: weight 0.2 == an unimportant memory at D = 4,
                                  # the existing start of 'pointer only'
W_TOTAL = 1.0                     # ACT-R source activation W
S_MAX = 2.0                       # ACT-R maximum associative strength S
SPREAD_CAP = 1.0                  # ceiling on S_i: focus can shrink (D_eff + 1) by at most exp(-1/d) = e^-2 (about 7x)
                                  # with d = 0.5; tunable, conservative by design

# Same stop list as jobs/continuity/topics_index.py, so cues match the topics index's keys.
STOP = set("a an the and or of to in on for with at by from is was be it its this that as into not no "
           "his her she he they them we our you your i my me drayden iris call".split())
CALL8_RE = re.compile(r"\b([0-9a-f]{8})\b")


# ---------------------------------------------------------------- existing pieces, unchanged
def distance(calls, days):
    """Existing distance D (memory_weight.assess)."""
    return max(0, calls) / CALL_SCALE + max(0.0, days) / DAY_SCALE


def effective_importance(importance, days_since_importance):
    """Existing 90-day half-life on importance."""
    return float(importance) * 0.5 ** (max(0.0, days_since_importance) / HALF_LIFE_DAYS)


def base_steps(D):
    return 0 if D < 1 else 1 if D < 2 else 2 if D < 4 else 3


def override_steps(base, I_eff):
    return min(base, 1) if I_eff >= HIGH else max(base - 1, 0) if I_eff >= MID else base


# ---------------------------------------------------------------- Finding 1
def base_level(distances, d=DECAY):
    """B = ln(sum (D_j + 1) ** -d). distances: one existing-distance value per use/anchor."""
    ds = [max(0.0, float(x)) for x in distances]
    if not ds:
        raise ValueError("a memory needs at least one use (its own time)")
    if d <= 0:
        raise ValueError("decay d must be > 0")
    return math.log(sum((x + 1.0) ** -d for x in ds))


def effective_distance(B, S=0.0, d=DECAY):
    """Activation turned back into the existing distance scale: D_eff = exp(-(B+S)/d) - 1, >= 0."""
    return max(0.0, math.exp(-(B + S) / d) - 1.0)


def total_activation(B, I_eff, S=0.0, d=DECAY, gain=IMPORTANCE_GAIN):
    """A = ln(1 + gain*I_eff) + (B + S)/d  (== ln(weight) when D_eff is not floored)."""
    return math.log(1.0 + gain * I_eff) + (B + S) / d


def assess_activation(use_distances, I_eff, S=0.0, d=DECAY, tau=TAU, use_threshold=True):
    """Weight, steps and threshold for one memory from its use distances, I_eff and spreading S."""
    B = base_level(use_distances, d)
    D_eff = effective_distance(B, S, d)
    weight = (1.0 + IMPORTANCE_GAIN * I_eff) / (1.0 + D_eff)
    A = math.log(weight)
    steps = override_steps(base_steps(D_eff), I_eff)
    below = A < tau
    held = bool(use_threshold and below and I_eff < HIGH and steps < 3)
    if held:
        steps = 3
    return {"B": round(B, 4), "S": round(S, 4), "A": round(A, 4), "D_eff": round(D_eff, 3),
            "I_eff": round(I_eff, 3), "weight": round(weight, 3), "steps": steps, "form": LABELS[steps],
            "below_threshold": below, "held_by_threshold": held, "uses": len(list(use_distances))}


def retrieval_probability(A, tau=TAU, s=0.25):
    """ACT-R retrieval probability 1 / (1 + exp((tau - A)/s)); smooth instead of a cliff."""
    z = (tau - A) / s
    if z > 700:
        return 0.0
    return 1.0 / (1.0 + math.exp(z))


# ---------------------------------------------------------------- Finding 3
def cues(text):
    """Content-word cues plus 8-hex call ids from focus text."""
    t = (text or "").lower()
    ws = {w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP and len(w) > 1}
    return ws | set(CALL8_RE.findall(t))


def fan_counts(memory_cues):
    """fan_j = number of items whose cue set holds j. memory_cues: {id: set of cues}."""
    fan = {}
    for cs in memory_cues.values():
        for c in cs:
            fan[c] = fan.get(c, 0) + 1
    return fan


def strength(fan, s_max=S_MAX):
    """S_ji = max(0, S_MAX - ln(fan_j))."""
    return max(0.0, s_max - math.log(max(1, fan)))


def spreading(focus_cues, item_cues, fan, w_total=W_TOTAL, s_max=S_MAX, cap=SPREAD_CAP):
    """S_i for one item: sum over focus cues associated with the item of (W/n) * S_ji, capped."""
    fc = set(focus_cues)
    if not fc:
        return 0.0
    wj = w_total / len(fc)
    s = sum(wj * strength(fan.get(c, 1), s_max) for c in fc & set(item_cues))
    return min(s, cap)


def spread_all(focus_cues, memory_cues, **kw):
    """{id: S_i} for every item, sharing one fan table."""
    fan = fan_counts(memory_cues)
    return {k: spreading(focus_cues, v, fan, **kw) for k, v in memory_cues.items()}


def cross_link_cues(memory_cues, in_focus_ids):
    """Cues of the memories already in focus: a focused memory primes its relatives."""
    out = set()
    for i in in_focus_ids:
        out |= set(memory_cues.get(i, ()))
    return out


def primed(focus_cues, memory_cues, n=8, min_s=1e-9, exclude=()):
    """The recall trigger, formalized: items ranked by spreading activation from the focus.
    Returns [(id, S)] for S > 0, highest first; these are what to look up first."""
    s = spread_all(focus_cues, memory_cues)
    rows = [(k, round(v, 4)) for k, v in s.items() if v > min_s and k not in set(exclude)]
    rows.sort(key=lambda kv: (-kv[1], kv[0]))
    return rows[:n]
