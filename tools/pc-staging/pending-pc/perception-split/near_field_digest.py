"""Near-Field Summary Map v1: digest builder (Iris, 2026-11-14; directed by Drayden).

Purpose: give Iris a compact stand-in for the ~24 KB hot_window_start.txt at call start
and during a call. Detail falls off with distance in time:
  near-field  = the latest turns of the current call, verbatim (echo lines removed)
  mid-field   = Drayden's own lines from earlier in this call and the previous call, trimmed
  far-field   = one pointer line per recent call log; full text stays on disk (lookup only)
Extractive only: nothing is paraphrased, so every quoted line is his real words.
Never deletes or edits a log. Writes:
  C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\context\\near_field_digest.txt
  C:\\Users\\<PC_USER>\\OneDrive\\GrokBot_Backup\\memory-architecture\\near_field_digest.txt
Run once:    python near_field_digest.py
Keep fresh:  python near_field_digest.py --watch   (rebuilds when the call log changes, every 45 s check)
"""
import sys, time, re
from pathlib import Path
sys.path.insert(0, r"C:\Users\<PC_USER>\GrokBot-CallCapture")
import call_context as cc
import json

# Perception split (perception_split.enabled). Needs perception_flag.py and perception_split.json next to
# this script. When on (default), mic lines matching Iris's speech within 40 s are left out of the digest
# and written to PERCEPTION_OUT instead (never read at call start). Off, or helper missing: old path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import perception_flag as pf
except Exception:  # noqa: BLE001
    pf = None
PERCEPTION_OUT = Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture\perception")

def split_on():
    try:
        return pf is not None and bool(pf.enabled())
    except Exception:  # noqa: BLE001
        return False

def without_echo(path, turns):
    """Split path: drop mic turns whose log line is an echo suspect; record them in the perception folder."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        found = pf.echo_lines(text)
    except Exception:  # noqa: BLE001
        return turns, 0
    if not found:
        return turns, 0
    keep = [t for t in turns if t.get("lineno") not in found]
    try:
        PERCEPTION_OUT.mkdir(parents=True, exist_ok=True)
        rows = [{"call": path.stem, "line": t["lineno"], "ratio": found[t["lineno"]], "text": t["text"]}
                for t in turns if t.get("lineno") in found]
        (PERCEPTION_OUT / (path.stem + ".echo.jsonl")).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return keep, len(found)

OUTS = [Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture\context\near_field_digest.txt"),
        Path(r"C:\Users\<PC_USER>\OneDrive\GrokBot_Backup\memory-architecture\near_field_digest.txt")]
NEAR_TURNS, NEAR_MAX, MID_MAX, PREV_MAX, LINE_CAP = 30, 4500, 2500, 1200, 160

def norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()

def dedupe(turns):
    out, last = [], ""
    for t in turns:
        n = norm(t["text"])
        if not n or n == last or (last and (n in last or last in n) and min(len(n), len(last)) > 12):
            if out and len(t["text"]) > len(out[-1]["text"]) and norm(out[-1]["text"]) in n:
                out[-1] = t
            last = n if len(n) > len(last) else last
            continue
        out.append(t); last = n
    return out

def line(t, cap=None):
    txt = t["text"] if not cap or len(t["text"]) <= cap else t["text"][:cap].rsplit(" ", 1)[0] + "..."
    who = "Drayden" if t["speaker"] == "You" else "Iris"
    return f"{cc.format_short(t['stamp'])} {who}: {txt}"

def fit(lines, budget):
    """Keep evenly spaced lines so the whole span is represented within the byte budget."""
    if sum(len(l) + 1 for l in lines) <= budget:
        return lines
    n = len(lines)
    for k in range(n, 0, -1):
        pick = [lines[round(i * (n - 1) / max(k - 1, 1))] for i in range(k)] if k > 1 else [lines[-1]]
        if sum(len(l) + 1 for l in pick) <= budget:
            return pick
    return []

def build():
    files = cc.list_log_files()
    if not files:
        return "# Near-field digest: no call logs found.\n"
    split = split_on()
    cur_raw, moved = cc.parse_log(files[-1]), 0
    if split:
        cur_raw, moved = without_echo(files[-1], cur_raw)  # new path; old path = flag off
    cur = dedupe(cur_raw)
    near = cur[-NEAR_TURNS:]
    near_lines = [line(t) for t in near]
    while sum(len(l) + 1 for l in near_lines) > NEAR_MAX and len(near_lines) > 5:
        near_lines.pop(0)
    earlier = cur[: len(cur) - len(near_lines)]
    mid = fit([line(t, LINE_CAP) for t in earlier if t["speaker"] == "You"], MID_MAX)
    prev_lines = []
    if len(files) > 1:
        prev_raw = cc.parse_log(files[-2])
        if split:
            prev_raw, _ = without_echo(files[-2], prev_raw)
        prev = dedupe(prev_raw)
        prev_lines = fit([line(t, LINE_CAP) for t in prev if t["speaker"] == "You"], PREV_MAX)
    far = []
    for p in files[-10:]:
        ts = cc.parse_log(p)
        if ts:
            far.append(f"{p.name}: {len(ts)} turns, {cc.format_short(ts[0]['stamp'])} to {cc.format_short(ts[-1]['stamp'])}")
    parts = [
        "# Near-Field Summary Map v1 - digest (stand-in for hot_window_start.txt)",
        f"# Built: {cc.format_stamp(cc.now())}",
        f"# Current call log: {files[-1].name}, {len(cur)} turns after removing echo lines",
        "# Quoted lines are verbatim (trimmed only). Full text: context\\hot_window.txt or call_context.py lookup.",
        (f"# Perception split ON: {moved} mic line(s) matching Iris's speech left out (kept in perception\\, not loaded)."
         if split else "# Perception split OFF (perception_split.enabled = false): old digest path."),
        "", f"## Near-field: latest {len(near_lines)} turns, verbatim", *near_lines,
        "", f"## Mid-field: Drayden's earlier lines this call ({len(mid)} kept)", *(mid or ["(none yet)"]),
        "", f"## Mid-field: Drayden's lines from previous call {files[-2].name if len(files) > 1 else ''} ({len(prev_lines)} kept)", *(prev_lines or ["(none)"]),
        "", "## Far-field: pointers only, not loaded", *far, "",
    ]
    return "\n".join(parts)

def write():
    text = build()
    for p in OUTS:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp"); tmp.write_text(text, encoding="utf-8"); tmp.replace(p)
    return len(text.encode("utf-8"))

if __name__ == "__main__":
    if "--watch" in sys.argv:
        last = None
        while True:
            try:
                f = cc.list_log_files()
                sig = (f[-1].name, f[-1].stat().st_mtime) if f else None
                if sig != last:
                    write(); last = sig
            except Exception as e:
                print("digest error:", e)
            time.sleep(45)
    else:
        print(f"wrote {write()} bytes to {OUTS[0]} and {OUTS[1]}")
