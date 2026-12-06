#!/usr/bin/env python3
"""Prediction error as the summary-keeping signal: Finding 7 of the Cognitive architecture
findings (research/Iris_Build_Wish_List.md), approved for build by Drayden on voice call
8d6121ae, 2026-11-24 about 10:00 PM MST. Pure functions; no I/O.

Rule: what was surprising in a call is what a summary must keep.

Prediction = what the record already led Iris to expect (earlier SUMMARIES blocks, the
topics index, where_we_are / present_shape). Error = how badly that prediction fits each
line of the call:
    surprisal(w)  = -log2 P(w | prior)        add-one-smoothed unigram model of the prior
                    (online: after each line is scored it joins the prior, so the prediction
                    updates within the call and a repeated point stops being surprising)
    lexical       = mean surprisal of the line's content words, z-scored against the call
    novelty       = share of the line's content words never seen in the prior
    reliability   = words / (words + RELIABILITY_K): short lines carry less evidence
    markers       = explicit expectation-violation cues ("actually", "turns out", "instead",
                    "changed my mind", "reversed", "surprised", "wasn't expected", ...)
    error         = reliability * (lexical_z + NOVELTY_WEIGHT * novelty) + MARKER_WEIGHT * min(markers, 2)
Lines whose error is at least KEEP_Z standard deviations above the call mean (or the top
KEEP_MIN lines, whichever is more) are 'must keep'. The audit then checks that a summary
covers each must-keep line (content-word overlap >= COVER_FRAC) and lists the misses.

This is advisory. It does not write, edit or block anything; closeout.py is unchanged.
Precision weighting (Finding 8: trusting clean relay text over the whisper log) is deferred
and NOT built; callers simply choose which source of lines to pass in.
"""
import math
import re
import statistics

from activation import STOP

NOVELTY_WEIGHT = 1.0
MARKER_WEIGHT = 0.75
KEEP_Z = 1.0
KEEP_MIN = 3
KEEP_MAX = 25
COVER_FRAC = 0.4
RELIABILITY_K = 4.0
MIN_WORDS = 4                      # lines shorter than this ("Okay.", "Yes.") are never scored

MARKERS = [
    r"\bactually\b", r"\bturns? out\b", r"\binstead\b", r"\bchanged? (?:my|his|her|our) mind\b",
    r"\bon second thought\b", r"\brevers(?:e|ed|ing)\b", r"\bsurpris(?:e|ed|ing)\b",
    r"\bunexpected(?:ly)?\b", r"\bdidn'?t expect\b", r"\bwasn'?t expect(?:ed|ing)\b",
    r"\bnot what (?:i|we|you) (?:expected|thought)\b", r"\bwrong\b", r"\bnever mind\b",
    r"\bscratch that\b", r"\bno longer\b", r"\bfor the first time\b", r"\bnew rule\b",
    r"\bfrom now on\b", r"\bdecid(?:e|ed)\b", r"\bcancel(?:led|ed)?\b", r"\bhalt(?:ed)?\b",
]
MARKER_RES = [re.compile(m, re.I) for m in MARKERS]
LINE_RE = re.compile(r"^(?P<stamp>\d{4}-\d{2}-\d{2} [^A-Za-z]*[AP]M [A-Z]{3})\s+(?P<who>[^:]{1,40}):\s*(?P<text>.*)$")


def content_words(text):
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'"))
            if w.strip("'") and w not in STOP and len(w) > 1]


class Prior:
    """Add-one-smoothed unigram model of what the record already holds."""

    def __init__(self, texts):
        self.counts = {}
        for t in texts:
            for w in content_words(t):
                self.counts[w] = self.counts.get(w, 0) + 1
        self.total = sum(self.counts.values())
        self.vocab = len(self.counts) + 1           # +1 for the unseen-word bucket

    def add(self, words):
        for w in words:
            if w not in self.counts:
                self.vocab += 1
            self.counts[w] = self.counts.get(w, 0) + 1
            self.total += 1

    def surprisal(self, w):
        return -math.log2((self.counts.get(w, 0) + 1) / (self.total + self.vocab))

    def seen(self, w):
        return w in self.counts


def marker_hits(text):
    return sum(1 for r in MARKER_RES if r.search(text or ""))


def score_lines(lines, prior, online=True):
    """lines: [str]. Returns [{i, text, words, lexical, novelty, markers, error, error_z}] for
    scorable lines, with error z-scored within the call. online=True updates the prior with each
    line after scoring it (the prediction learns as the call goes)."""
    rows = []
    for i, text in enumerate(lines):
        ws = content_words(text)
        if len(ws) >= MIN_WORDS:
            lex = sum(prior.surprisal(w) for w in ws) / len(ws)
            nov = sum(1 for w in ws if not prior.seen(w)) / len(ws)
            rows.append({"i": i, "text": text, "words": len(ws), "lexical": lex, "novelty": nov,
                         "markers": marker_hits(text)})
        if online:
            prior.add(ws)
    if not rows:
        return rows
    mu = statistics.fmean(r["lexical"] for r in rows)
    sd = statistics.pstdev([r["lexical"] for r in rows]) or 1.0
    raw = []
    for r in rows:
        r["lexical_z"] = (r["lexical"] - mu) / sd
        rel = r["words"] / (r["words"] + RELIABILITY_K)
        raw.append(rel * (r["lexical_z"] + NOVELTY_WEIGHT * r["novelty"]) + MARKER_WEIGHT * min(r["markers"], 2))
    emu = statistics.fmean(raw)
    esd = statistics.pstdev(raw) or 1.0
    for r, e in zip(rows, raw):
        r["error"] = round(e, 4)
        r["error_z"] = round((e - emu) / esd, 4)
        r["lexical"] = round(r["lexical"], 4)
        r["lexical_z"] = round(r["lexical_z"], 4)
        r["novelty"] = round(r["novelty"], 4)
    return rows


def must_keep(rows, keep_z=KEEP_Z, keep_min=KEEP_MIN, keep_max=KEEP_MAX):
    """The surprising lines a summary must keep, in call order."""
    if not rows:
        return []
    ranked = sorted(rows, key=lambda r: (-r["error_z"], r["i"]))
    chosen = [r for r in ranked if r["error_z"] >= keep_z]
    if len(chosen) < keep_min:
        chosen = ranked[:keep_min]
    chosen = chosen[:keep_max]
    return sorted(chosen, key=lambda r: r["i"])


def covered(line, summary_words, frac=COVER_FRAC):
    ws = set(content_words(line))
    if not ws:
        return True
    return len(ws & summary_words) / len(ws) >= frac


def audit(lines, prior_texts, summary_text, online=True, **kw):
    """Score a call against its prior and check a summary. Returns {kept, missing, scored, coverage}."""
    prior = Prior(prior_texts)
    rows = score_lines(lines, prior, online=online)
    keep = must_keep(rows, **kw)
    sw = set(content_words(summary_text))
    missing = [r for r in keep if not covered(r["text"], sw)]
    return {"scored": len(rows), "kept": keep, "missing": missing,
            "coverage": round(1 - len(missing) / len(keep), 3) if keep else 1.0}


def relay_lines(text):
    """Speech lines of a transcripts/relay/<call8>.relay.txt dump: [(stamp, who, text)]."""
    out = []
    for ln in (text or "").splitlines():
        m = LINE_RE.match(ln.strip())
        if m:
            out.append((m.group("stamp"), m.group("who").strip(), m.group("text").strip()))
    return out
