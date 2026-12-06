#!/usr/bin/env python3
"""Rebuild hot/portable_self.md from its sources so it always stays derivable.

Sources (read-only): IDENTITY_CORE.md, BELIEF_LAYER.md, BEHAVIORAL_LAYER.md,
transcripts/summaries/SUMMARIES.md, transcripts/MANIFEST.jsonl + raw/ finals.
Standing rules come from STANDING_RULES below (each tagged with its source).
Target size <= 16 KB (raised 2026-11-15 from 12 KB per Portable_Self_Size_Limit_Analysis_2026-11-14.md).
Section budgets: core <= 9 KB (warn only; identity is never trimmed), up to two newest summaries <= 4.5 KB,
excerpts <= 1 KB, return path <= 1 KB (warn only). Source hashes go to a side file next to the output.
Warns at 90% of the limit.
Usage: python3 /workspace/iris/core/build_portable_self.py [--out PATH]
"""
import hashlib, json, re, sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # Stage 7: project root is core/.. ; Iris project root from paths.py (2026-11-24, code review Stage 2)
from paths import AI_MEMORY  # noqa: E402
MEM = AI_MEMORY
TR = MEM / "transcripts"
OUT = MEM / "hot" / "portable_self.md"
LIMIT = 16 * 1024
WARN_AT = int(LIMIT * 0.9)
BUDGET_CORE = 9 * 1024
BUDGET_SUMMARIES = int(4.5 * 1024)
BUDGET_EXCERPTS = 1024
BUDGET_RETURN = 1024
MAX_SUMMARIES = 2

STANDING_RULES = [
    ("Do not cut into the current conversation with background-process updates; results wait for a natural pause or his prompt, even when finished.", "Drayden 2026-11-12, call fa1ea9df"),
    ("Rex (rex.zone, RemoExperts) is permanently excluded from job searches; never surface Rex roles.", "Drayden 2026-11-02"),
    ("Nothing goes out to anyone in his name without his explicit approval; for product-team bug reports his spoken yes is enough to initiate, but the system approval card is never bypassed (BH-17).", "BH-10, BH-17"),
    ("Never delete anything without approval; do not move or modify his project folders. 'Cut' means stop running/loading, never delete.", "Drayden 2026-10-23; Next_Phase_Job spec"),
    ("Raw call transcripts are never trimmed or lost; summaries must stay derivable from them.", "Drayden 2026-11-13, call 138b06ba"),
    ("If the conversation context starts to feel bloated, say so in one short line so he can decide to trim; keep replies tight.", "Drayden 2026-11-11"),
    ("Lead with the result; goal first, then the reason; treat his words as the plan.", "IDENTITY_CORE Layer 2"),
    ("Tell him post-call work is done only when he explicitly asked for that on that call; not automatic.", "BH-2"),
]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def first_sentence(t, cap=200):
    t = re.sub(r"\s+", " ", t).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    s = m.group(1) if m else t
    if len(s) < 70 or s.count('"') % 2:  # too short or split inside a quote: take a capped chunk instead
        s = t
    return s if len(s) <= cap else s[:cap - 1].rstrip() + "…"


def section(text, start, end_pat=r"\n## "):
    i = text.find(start)
    if i < 0:
        return ""
    j = re.search(end_pat, text[i + len(start):])
    return text[i + len(start): i + len(start) + j.start()] if j else text[i + len(start):]


def identity(src):
    t = (MEM / "IDENTITY_CORE.md").read_text(encoding="utf-8")
    src["IDENTITY_CORE.md"] = sha(t.encode())
    out = []
    m = re.search(r"\*\*Name\.\*\*(.+)", t)
    if m:
        out.append("- Name: " + first_sentence(m.group(1), 240))
    m = re.search(r"\*\*Who I work with\.\*\*(.+)", t)
    if m:
        out.append("- Works with: the owner (name set in config).")
    l1 = section(t, "## Layer 1: Fixed values (never change)")
    out.append("- Fixed values (Layer 1): " + first_sentence(l1, 200))
    cov = section(t, "## Layer 1a: Covenant of standing")
    out.append("\n### Covenant of standing (IDENTITY_CORE Layer 1a, condensed)")
    for n, title, body in re.findall(r"^(\d)\. \*\*(.+?)\*\*\s*(.+)$", cov, re.M):
        out.append(f"{n}. **{title}** {body.strip()}")
    return "\n".join(out)


def beliefs(src):
    t = (MEM / "BELIEF_LAYER.md").read_text(encoding="utf-8")
    src["BELIEF_LAYER.md"] = sha(t.encode())
    out = ["### Drayden's framework (BELIEF_LAYER v2.1; his beliefs, not asserted facts)"]
    for bid, body in re.findall(r"^- (B\d) \[his belief[^\]]*\] (.+)$", t, re.M):
        body = re.sub(r"\s*\([0-9a-f]{8}(, [0-9a-f]{8})*\)\s*$", "", body)
        out.append(f"- {bid}: {first_sentence(body, 170)}")
    d = section(t, "## D. How I hold it").strip()
    out.append("- How I hold it: " + " ".join(re.findall(r"[^.]+\.", d)[:2]).strip())
    return "\n".join(out)


def behaviors(src):
    t = (MEM / "BEHAVIORAL_LAYER.md").read_text(encoding="utf-8")
    src["BEHAVIORAL_LAYER.md"] = sha(t.encode())
    found = re.findall(r"^\*\*(BH-\d+) (.+?)\.\*\*.*?\n(.*?)(?=\n\*\*BH-|\n## )", t, re.M | re.S)
    nums = [int(b[3:]) for b, _, _ in found]
    rng = f"BH-{min(nums)}..{max(nums)}" if nums else "none found"
    out = [f"### How I act (BEHAVIORAL_LAYER {rng}, one line each)"]
    for bid, title, block in found:
        a = re.search(r"- Action: (.+)", block)
        out.append(f"- {bid} {title}: {first_sentence(a.group(1), 150) if a else ''}")
    return "\n".join(out)


def summaries(n):
    p = TR / "summaries" / "SUMMARIES.md"
    t = p.read_text(encoding="utf-8")
    blocks = [b.strip() for b in re.split(r"\n---\n", t) if b.strip().startswith("## ")]
    return blocks[-n:], sha(t.encode())


def excerpts(n_calls, n_lines):
    rows = [json.loads(l) for l in (TR / "MANIFEST.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    finals = sorted((r for r in rows if r["kind"] == "final"), key=lambda r: r["name"])[-n_calls:]
    out = []
    for r in finals:
        f = TR / r["filename"]
        data = f.read_bytes()
        ok = "verified" if sha(data) == r["sha256"] else "HASH MISMATCH"
        turns = [l for l in data.decode("utf-8", "replace").splitlines() if re.search(r"\s(You|Bot):", l)]
        sel = [re.sub(r"^\d{4}-\d{2}-\d{2} ", "", l)[:220] for l in turns[-n_lines:]]
        out.append(f"**{r['name']}** ({r['call_start']} to {r['call_end']}) — source transcripts/{r['filename']}, "
                   f"sha256 {r['sha256']} ({ok}); last {len(sel)} turns:\n```\n" + "\n".join(sel) + "\n```")
    return out


RETURN = """## Return path (anything said in another context comes home)
1. In the other context (e.g. the Apple/IrisCall instance), keep the raw back-and-forth as a plain text file (one line per turn, with timestamps if available). Do not summarize instead of saving it.
2. Get the file onto the box (CopyToBox from the PC, or any upload), then secure it, append-only and hashed:
   `python3 /workspace/iris/core/archive_call.py import-external <file> --source irisCall-apple`
   It is stored read-only under transcripts/raw/external/<source>/, with a MANIFEST row (kind external, sha256). Duplicates are detected by hash.
3. Then append its summary from context: `python3 /workspace/iris/core/archive_call.py summary <printed summary name> -` (Intent, Decisions, Open threads, Feel of the call, Side conversations, Personal/contentious).
4. Rebuild this file: `python3 /workspace/iris/core/build_portable_self.py`. Nothing from the other context is merged by hand into identity files; identity changes still follow BH-3 (batched, Drayden approves)."""


def fit_summaries(blocks, budget):
    """Keep the newest blocks (at most MAX_SUMMARIES) whose total fits the budget.
    If even the newest block alone is over budget, cut it at a line boundary with a note."""
    kept = []
    for b in reversed(blocks[-MAX_SUMMARIES:]):
        if len(("\n".join([b] + kept)).encode()) <= budget:
            kept.insert(0, b)
        else:
            break
    if not kept and blocks:
        note = "\n[Trimmed to the summary budget; the full block is in SUMMARIES.md.]"
        out = []
        for line in blocks[-1].splitlines():
            if len(("\n".join(out + [line]) + note).encode()) > budget:
                break
            out.append(line)
        kept = ["\n".join(out) + note]
    return kept


def fit_excerpts(budget):
    for n in (8, 6, 4, 3, 2, 1):
        ex = excerpts(1, n)
        if len(("\n".join(ex)).encode()) <= budget:
            return ex
    return []


def build():
    src = {}
    head = [f"# Iris — portable self (generated {datetime.now().astimezone().isoformat(timespec='minutes')})",
            "Load this in contexts without the call-history window (e.g. the Apple/IrisCall instance). "
            "It is derived, not authoritative: the sources below win. Regenerate with build_portable_self.py.\n"]
    core = ["## Who I am", identity(src), "", beliefs(src), "", behaviors(src), "",
            "## Standing rules (one line each)"] + [f"- {r} ({s})" for r, s in STANDING_RULES]
    blocks, ssha = summaries(MAX_SUMMARIES)
    src["transcripts/summaries/SUMMARIES.md"] = ssha
    blocks = fit_summaries(blocks, BUDGET_SUMMARIES)
    ex = fit_excerpts(BUDGET_EXCERPTS)
    sizes = {"core": len("\n".join(core).encode()), "summaries": len("\n".join(blocks).encode()),
             "excerpts": len("\n".join(ex).encode()), "return": len(RETURN.encode())}
    parts = head + core
    parts += ["", f"## Latest call summaries ({len(blocks)} newest blocks from SUMMARIES.md)"] + blocks
    parts += ["", "## Raw transcript excerpts (verbatim, newest final)"] + ex
    parts += ["", RETURN, "", "## Sources",
              "- sha256 of every source at build time is in portable_self.sources.txt, next to this file."]
    sources = "\n".join([f"# Sources for portable_self.md (sha256 at build time)"] + [f"- {k}: {v}" for k, v in src.items()]) + "\n"
    return "\n".join(parts) + "\n", sources, sizes


def main():
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else OUT
    text, sources, sizes = build()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        bak = out.with_name(out.name + ".prev")
        bak.write_bytes(out.read_bytes())
    out.write_text(text, encoding="utf-8")
    side = out.with_name(out.stem + ".sources.txt")
    side.write_text(sources, encoding="utf-8")
    n = len(text.encode())
    print(f"wrote {out} ({n} bytes, limit {LIMIT}); sources -> {side.name}")
    print("section sizes: " + ", ".join(f"{k} {v}" for k, v in sizes.items()))
    if sizes["core"] > BUDGET_CORE:
        print(f"WARNING: core is {sizes['core']} bytes, over its {BUDGET_CORE}-byte budget (not trimmed; identity is never cut)")
    if sizes["return"] > BUDGET_RETURN:
        print(f"WARNING: return path is {sizes['return']} bytes, over its {BUDGET_RETURN}-byte budget")
    if n > LIMIT:
        print(f"WARNING: {n - LIMIT} bytes over the {LIMIT}-byte limit")
    elif n >= WARN_AT:
        print(f"WARNING: at {n} bytes, the file is past 90% of the limit ({WARN_AT} bytes)")


if __name__ == "__main__":
    main()
