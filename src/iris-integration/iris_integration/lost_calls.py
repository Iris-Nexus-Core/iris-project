"""F18 lost-call detection and reconstruction draft, Iris side (read-only; drafts go to staging).

Base design: base_agent_beta.reconstruct (a session that started but never ended is rebuilt from
its chains through the normal save path). Iris has no chains, so the Iris version works from what
exists: secured raw logs, SUMMARIES.md and the close-out notes.

  find_unsummarized   a secured final log with no summary block -> rebuildable from the log
  find_no_log_calls   calls the close-out notes say left no PC log -> unrecoverable (no data)
  draft_from_log      a reconstruction draft (times, turn counts, pointers) for review; it is not
                      written anywhere Iris loads and never goes through archive_call.py here
"""
import re
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M \w+)\s+(You|Bot|Them|System):\s?(.*)$")
NO_LOG = re.compile(r"Calls? ([0-9a-f]{8}(?:, [0-9a-f]{8})*(?:,? and [0-9a-f]{8})?) \(([^)]*)\): no PC log exists")


def find_unsummarized(raw_dir, summaries_md) -> list[str]:
    """Secured final logs with no summary block and no mention anywhere in SUMMARIES.md."""
    return [r["log"] for r in summary_status(raw_dir, summaries_md) if r["status"] == "no_summary"]


def summary_status(raw_dir, summaries_md) -> list[dict]:
    """Every secured final log without its own summary block: 'mentioned' (covered inside another
    call's summary, e.g. as a short log) or 'no_summary'; also says if it predates the first block."""
    text = Path(summaries_md).read_text(encoding="utf-8")
    have = set(re.findall(r"^## (call-[\d-]+\.txt)", text, re.M))
    first = min(have) if have else None
    finals = sorted(p.name for p in Path(raw_dir).glob("call-*.txt") if ".variant-" not in p.name)
    ranged = set()
    for m in re.finditer(r"(call-\d{4}-\d{2}-\d{2})-(\d{2}) through -(\d{2})", text):
        ranged |= {f"{m.group(1)}-{n:02d}" for n in range(int(m.group(2)), int(m.group(3)) + 1)}
    out = []
    for f in finals:
        if f in have:
            continue
        stem = f[:-4]
        out.append({"log": f, "status": "mentioned" if (stem in text or stem in ranged) else "no_summary",
                    "predates_first_summary_block": bool(first and f < first)})
    return out


def find_no_log_calls(closeout_notes) -> list[dict]:
    out = []
    for m in NO_LOG.finditer(Path(closeout_notes).read_text(encoding="utf-8")):
        ids = re.findall(r"[0-9a-f]{8}", m.group(1))
        out.append({"call_ids": ids, "when": m.group(2), "status": "unrecoverable",
                    "why": "no PC log exists; there is no data to rebuild from"})
    return out


def draft_from_log(log_path) -> dict:
    lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    turns = [LINE.match(l) for l in lines]
    turns = [m for m in turns if m]
    if not turns:
        return {"log": str(log_path), "ok": False, "reason": "no timestamped turns; nothing to rebuild"}
    who = {}
    for m in turns:
        who[m.group(2)] = who.get(m.group(2), 0) + 1
    return {"log": Path(log_path).name, "ok": True, "first": turns[0].group(1), "last": turns[-1].group(1),
            "turns": len(turns), "by_speaker": who, "ended_line": any(l.startswith("# Ended") for l in lines),
            "status": "draft for close-out review; not saved into memory"}
