"""Response triage (Phase A, rule-based, no model call).

Iris reads each backend reply before speaking it:
  1. split into spans (sentences / list items),
  2. tag each span: "iris" (substance she keeps), "borrowed" (stock assistant
     phrasing, hedges, disclaimers, sign-offs) or "boilerplate" (formatting
     that does not belong in speech: headers, code fences, tables, bullets),
  3. reformulate the kept spans into a spoken cadence: contractions, short
     sentences, pause markers, no list syntax.
A later model-assisted rewrite plugs in through `rewrite_hook` (callable
str -> str); it is None in Phase A.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

PAUSE = " <pause> "         # short pause marker (~0.3-0.5 s, per voice design)
LONG_PAUSE = " <pause long> "

# Whole-span borrowed patterns: stock assistant phrases with no substance.
BORROWED_SPAN = [
    r"^(great|good|excellent) question\b",
    r"^(certainly|absolutely|of course|sure)[!.,]",
    r"^i('d| would) be (happy|glad) to help",
    r"^i hope (this|that) helps",
    r"^(let me know|feel free to (ask|reach out)) if",
    r"^as an ai\b",
    r"^i('m| am) (just )?an ai\b",
    r"^(please )?(note|keep in mind) that (i|this is not)",
    r"^(this|it) is not (financial|legal|medical|professional) advice",
    r"^(i )?(apologi[sz]e|sorry) for (any|the) confusion",
    r"^in (conclusion|summary)[,:]?\s*$",
    r"^happy to help",
    r"^is there anything else",
    r"^thanks for (asking|your question)",
]
# Leading filler that is stripped while the rest of the span is kept.
LEADING_FILLER = [
    r"^(great|good) question[!.,]?\s*",
    r"^(certainly|absolutely|of course|sure)[!,.]\s*",
    r"^(so|well),\s+",
    r"^it('s| is) (worth noting|important to note) that\s+",
    r"^(overall|in summary|in conclusion|to summari[sz]e),\s*",
]
HEDGES = [
    (r"\bit seems (like|that)\s+", ""),
    (r"\bi think that\s+", "I think "),
    (r"\bperhaps\s+", "maybe "),
    (r"\bin order to\b", "to"),
    (r"\butili[sz]e\b", "use"),
    (r"\bdelve into\b", "look at"),
    (r"\bleverage\b", "use"),
    (r"\bfurthermore,?\s*", "also, "),
    (r"\badditionally,?\s*", "also, "),
    (r"\bhowever,\s*", "but "),
]
CONTRACTIONS = [
    (r"\bI am\b", "I'm"), (r"\bI will\b", "I'll"), (r"\bI have\b", "I've"),
    (r"\bit is\b", "it's"), (r"\bthat is\b", "that's"), (r"\bthere is\b", "there's"),
    (r"\byou are\b", "you're"), (r"\bwe are\b", "we're"), (r"\bthey are\b", "they're"),
    (r"\bdo not\b", "don't"), (r"\bdoes not\b", "doesn't"), (r"\bdid not\b", "didn't"),
    (r"\bis not\b", "isn't"), (r"\bare not\b", "aren't"), (r"\bcannot\b", "can't"),
    (r"\bwill not\b", "won't"), (r"\bwould not\b", "wouldn't"), (r"\bshould not\b", "shouldn't"),
    (r"\blet us\b", "let's"), (r"\bwhat is\b", "what's"),
]
BOILERPLATE_LINE = [
    r"^\s*#{1,6}\s",            # markdown header
    r"^\s*```",                 # code fence
    r"^\s*\|.*\|\s*$",          # table row
    r"^\s*[-*_]{3,}\s*$",       # rule
]
LIST_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")


@dataclass
class Span:
    text: str
    tag: str            # iris | borrowed | boilerplate
    reason: str = ""


@dataclass
class TriageResult:
    spans: list[Span]
    spoken: str
    stats: dict = field(default_factory=dict)


def _split(text: str) -> list[tuple[str, bool]]:
    """Return (span, was_list_item). Code blocks are kept as single boilerplate spans."""
    out, in_code = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out.append((line, False)); continue
        if in_code:
            out.append(("```" + line, False)); continue   # mark as code
        if not line.strip():
            continue
        is_item = bool(LIST_ITEM.match(line))
        body = LIST_ITEM.sub("", line) if is_item else line
        if any(re.match(p, line) for p in BOILERPLATE_LINE):
            out.append((line, False)); continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", body.strip()):
            if s.strip():
                out.append((s.strip(), is_item))
    return out


def tag_span(s: str) -> Span:
    low = s.strip().lower()
    if any(re.match(p, s) for p in BOILERPLATE_LINE) or s.startswith("```"):
        return Span(s, "boilerplate", "formatting not suited to speech")
    for p in BORROWED_SPAN:
        if re.match(p, low):
            # a borrowed opener followed by real content is kept after stripping
            rest = _strip_filler(s)
            if rest != s and len(rest.split()) >= 4:
                return Span(rest, "iris", "stripped stock opener")
            return Span(s, "borrowed", f"stock phrase: {p}")
    return Span(s, "iris", "")


def _strip_filler(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        for p in LEADING_FILLER:
            s = re.sub(p, "", s, flags=re.I)
    return s[:1].upper() + s[1:] if s else s


def _clean_markup(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), s)
    s = re.sub(r"(?<!\w)[*_`](.+?)[*_`](?!\w)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)     # links -> text
    s = s.replace(" - ", ", ").replace(";", ",")
    return re.sub(r"\s{2,}", " ", s).strip()


def _cadence(s: str, max_words: int) -> list[str]:
    s = _strip_filler(_clean_markup(s))
    for p, r in HEDGES:
        s = re.sub(p, r, s, flags=re.I)
    for p, r in CONTRACTIONS:
        s = re.sub(p, r, s)
    s = s[:1].upper() + s[1:] if s else s
    words = s.split()
    if len(words) <= max_words:
        return [s]
    # break long sentences at commas / conjunctions near the middle
    out, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words // 2 and (w.endswith(",") or w.lower() in ("and", "but", "so", "because")):
            seg = " ".join(cur).rstrip(",")
            if seg.lower().endswith((" and", " but", " so", " because")):
                last = seg.rsplit(" ", 1)
                seg, carry = last[0], [last[1]]
            else:
                carry = []
            out.append(seg.rstrip(",") + ".")
            cur = carry
    if cur:
        out.append(" ".join(cur))
    return [o[:1].upper() + o[1:] for o in out]


def triage(text: str, *, max_sentence_words: int = 18,
           rewrite_hook: Callable[[str], str] | None = None) -> TriageResult:
    spans = [tag_span(s) for s, _ in _split(text)]
    kept, out = [], []
    for sp in spans:
        if sp.tag == "iris":
            kept.extend(_cadence(sp.text, max_sentence_words))
    for i, k in enumerate(kept):
        k = k.strip()
        if k and k[-1] not in ".!?":
            k += "."
        out.append(k)
    spoken = PAUSE.join(out).strip()
    if rewrite_hook is not None:
        spoken = rewrite_hook(spoken)
    stats = {t: sum(1 for s in spans if s.tag == t) for t in ("iris", "borrowed", "boilerplate")}
    stats["spoken_sentences"] = len(out)
    return TriageResult(spans, spoken, stats)
