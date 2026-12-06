#!/usr/bin/env python3
"""Post-interaction memory capture for Iris (v1, November 15, 2026). Stdlib only, text only.

Purpose: after an interaction ends, keep a small, bounded "warm" record (a rolling
summary plus the last few raw turns) so that any surface, including the iPhone,
can reload contextual memory of what just happened. Design decision: package doc
section 6.1.1 (keep it light; no per-message pre-answer write). Full rules: warm/README.md.

Warm folder (default /workspace/iris/ai-memory/warm, override with --warm-dir
or the IRIS_WARM_DIR environment variable):
  rolling_summary.md    newest-first short notes written by Iris, bounded
  last_turns.md         last N verbatim turns of the most recent interaction (replaced each capture)
  checkpoint.json       mid-interaction safety copy (overwritten in place, never grows)
  capture_ledger.jsonl  append-only, one line per capture or recovery
  rolled_off.md         append-only home for notes pushed out of rolling_summary.md
  *.prev                one-generation backup of a file taken just before it is replaced

Subcommands:
  capture     end of interaction: add Iris's note, replace last_turns, finalize checkpoint, log
  checkpoint  during an interaction: tail the log + current rolling summary into checkpoint.json
              (--every SECONDS repeats; default interval 180 s; stops on '# Ended' or --max-minutes)
  freshness   start side: report checkpoint state recent / stale / missing with age (threshold 30 min)
  recover     start side, when stale: rebuild the last N turns from a raw log (prints; --write saves)

The script never writes to its source logs; it opens them read-only. It never invents
content: the only prose it stores is the note Iris supplies.
"""
import argparse, hashlib, json, os, re, sys, tempfile, time
from datetime import datetime
from pathlib import Path

# Perception split (perception_split.enabled; config/perception_split.json). When on (the default),
# mic-side lines that are the agent's own voice heard back are kept out of last_turns and the
# checkpoint; they stay in the raw log and in the perception store (perception/perception.py pull).
# When off, or if the helper cannot be loaded, the old path runs unchanged.
try:
    for _d in (Path(__file__).resolve().parent / "perception", Path(__file__).resolve().parent,
               Path(__file__).resolve().parent.parent / "perception"):  # Stage 7: core/ sits one level below perception/
        if (_d / "perception_flag.py").exists() and str(_d) not in sys.path:
            sys.path.insert(0, str(_d))
    import perception_flag as _perception  # noqa: E402
except Exception:  # noqa: BLE001
    _perception = None


def perception_split_on():
    try:
        return _perception is not None and bool(_perception.enabled())
    except Exception:  # noqa: BLE001
        return False


def drop_echo_lines(text):
    """Split path: remove mic-side lines that match the agent's speech nearby. Returns (text, n_dropped)."""
    found = _perception.echo_lines(text)
    if not found:
        return text, 0
    keep = [l for i, l in enumerate(text.splitlines(), 1) if i not in found]
    return "\n".join(keep) + ("\n" if text.endswith("\n") else ""), len(found)

def _iris_project_root():
    """Project root from paths.py (2026-11-24, code review Stage 2). Returns None when this copy
    runs outside the project or paths.py cannot be loaded; the line below then falls back to this
    module's own folder or config search, so a copied module keeps working."""
    try:
        import importlib.util as _ilu, pathlib as _pl
        for _d in _pl.Path(__file__).resolve().parents:
            if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir():
                _s = _ilu.spec_from_file_location("iris_paths", _d / "paths.py")
                _m = _ilu.module_from_spec(_s)
                _s.loader.exec_module(_m)
                return _pl.Path(_m.PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        pass
    return None


PROJECT_ROOT = _iris_project_root()
DEFAULT_WARM = Path(os.environ.get("IRIS_WARM_DIR", str((PROJECT_ROOT or Path(__file__).resolve().parent) / "ai-memory" / "warm")))
NOTE_MAX_CHARS = 800          # one rolling-summary note
SUMMARY_MAX_ENTRIES = 10      # full notes kept in rolling_summary.md
SUMMARY_MAX_BYTES = 6000      # byte cap for rolling_summary.md
TURNS_DEFAULT = 6
TURNS_MAX = 12
TURNS_MAX_BYTES = 3000        # byte cap for the turns block
TURN_MAX_CHARS = 1500         # one turn longer than this keeps its last part only
TAIL_BYTES = 65536            # checkpoint/recover read only the end of a log
CHECKPOINT_EVERY_S = 180
FRESH_THRESHOLD_MIN = 30

STAMP = r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M \w+"
VOICE_RE = re.compile(rf"^({STAMP})\s+(You|Bot|Them|System):\s?(.*)$")
CHAT_RE = re.compile(rf"^(?:\[?({STAMP}|\d{{4}}-\d{{2}}-\d{{2}}[T ][\d:]+\S*)\]?\s+)?([A-Z][A-Za-z]{{0,19}}):\s?(.*)$")
ENDED_RE = re.compile(rf"^# Ended ({STAMP})", re.M)
ENTRY_HEAD = "### "
SUMMARY_HEADER = (
    "# Iris rolling summary (warm memory)\n\n"
    "Owner: the owner; Prepared by: Iris, at the direction of Drayden\n"
    "Newest first. Each note is written by Iris at the end of an interaction. "
    "Bounded: {n} notes or {b} bytes; older notes move to rolled_off.md. Rules: README.md.\n\n"
)


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def now_label():
    d = datetime.now().astimezone()
    return d.strftime("%Y-%m-%d ") + d.strftime("%I:%M %p").lstrip("0") + " " + (d.tzname() or "")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def atomic_write(path, text, backup=True):
    """Write via temp file + rename; keep one .prev generation of the old file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        prev = path.with_name(path.name + ".prev")
        atomic_write(prev, path.read_text(encoding="utf-8"), backup=False)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def append_line(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(text if text.endswith("\n") else text + "\n")


def read_source(path, tail=False):
    """Read a log read-only. tail=True reads only the last TAIL_BYTES (cheap for live logs)."""
    p = Path(path)
    with open(p, "rb") as f:
        if tail:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
            if size > TAIL_BYTES:
                data = data.split(b"\n", 1)[-1]  # drop the partial first line
        else:
            data = f.read()
    return data


def parse_turns(text):
    """A turn = consecutive lines from the same speaker. Lines are kept verbatim.
    Voice logs: 'YYYY-MM-DD h:mm:ss AM MST  You: ...'. Chat excerpts: 'Name: ...'
    (optional timestamp); unprefixed lines continue the previous turn. '#' header lines are skipped."""
    turns = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        m = VOICE_RE.match(line) or CHAT_RE.match(line)
        if m:
            spk = m.group(2)
            if turns and turns[-1]["speaker"] == spk:
                turns[-1]["lines"].append(line)
            else:
                turns.append({"speaker": spk, "stamp": m.group(1) or "", "lines": [line]})
        elif turns:
            turns[-1]["lines"].append(line)
    return turns


def last_turns(text, n):
    n = max(1, min(int(n), TURNS_MAX))
    if perception_split_on():
        text, _ = drop_echo_lines(text)  # new path; old path = flag off (text used as-is)
    out = []
    for t in parse_turns(text)[-n:]:
        body = "\n".join(t["lines"])
        if len(body) > TURN_MAX_CHARS:
            body = "[... earlier part of this turn cut for size]\n" + body[-TURN_MAX_CHARS:]
        out.append({"speaker": t["speaker"], "stamp": t["stamp"], "text": body})
    while len(out) > 1 and len(json.dumps(out, ensure_ascii=False).encode()) > TURNS_MAX_BYTES:
        out.pop(0)  # drop oldest turns until under the byte cap
    return out


def turns_block(turns):
    return "\n\n".join(t["text"] for t in turns) + ("\n" if turns else "")


def interaction_end(text):
    m = ENDED_RE.search(text)
    if m:
        return m.group(1), True
    stamps = re.findall(rf"^({STAMP})\s", text, re.M)
    return (stamps[-1] if stamps else None), False


# ---------------- rolling summary ----------------

def split_entries(md):
    parts = md.split("\n" + ENTRY_HEAD)
    return [ENTRY_HEAD + p.strip() + "\n" for p in parts[1:]]


def check_note(note):
    note = note.strip()
    if not note:
        raise SystemExit("REFUSED: empty note. Iris writes the note; the script never invents one.")
    if len(note) > NOTE_MAX_CHARS:
        raise SystemExit(f"REFUSED: note is {len(note)} characters; cap is {NOTE_MAX_CHARS}. Shorten it.")
    if any(l.startswith(ENTRY_HEAD) or l.startswith("# ") for l in note.splitlines()):
        raise SystemExit("REFUSED: note lines may not start with '# ' or '### ' (reserved for structure).")
    return note


def add_to_rolling(warm, head, note):
    path = warm / "rolling_summary.md"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    entries = [f"{ENTRY_HEAD}{head}\n{note}\n"] + split_entries(old)
    header = SUMMARY_HEADER.format(n=SUMMARY_MAX_ENTRIES, b=SUMMARY_MAX_BYTES)
    rolled = []
    while len(entries) > 1 and (len(entries) > SUMMARY_MAX_ENTRIES or
                                len((header + "\n".join(entries)).encode()) > SUMMARY_MAX_BYTES):
        rolled.insert(0, entries.pop())
    if rolled:  # oldest notes leave the warm file verbatim, never deleted
        for e in reversed(rolled):
            append_line(warm / "rolled_off.md", f"{e.rstrip()}\n(rolled off {now_iso()})\n")
    atomic_write(path, header + "\n".join(entries))
    return len(entries), len(rolled)


def write_last_turns(warm, iid, surface, src, turns, label):
    text = (f"# Last raw turns ({label})\n\n"
            f"Interaction: {iid} | Surface: {surface} | Source: {src}\n"
            f"Written: {now_label()} | Turns: {len(turns)} (verbatim lines; cap {TURNS_MAX} turns, {TURNS_MAX_BYTES} bytes)\n\n"
            + turns_block(turns))
    atomic_write(warm / "last_turns.md", text)


# ---------------- subcommands ----------------

def capture(warm, source, iid, surface, note, n=TURNS_DEFAULT):
    """End-of-interaction capture. Returns the ledger row."""
    warm = Path(warm)
    note = check_note(note)
    data = read_source(source)
    text = data.decode("utf-8", errors="replace")
    turns = last_turns(text, n)
    if not turns:
        raise SystemExit(f"REFUSED: no speaker turns found in {source}")
    end, ended = interaction_end(text)
    head = f"{end or now_label()} | {iid} | {surface}"
    kept, rolled = add_to_rolling(warm, head, note)
    write_last_turns(warm, iid, surface, source, turns, "end-of-interaction capture")
    row = {"at": now_iso(), "kind": "capture", "interaction_id": iid, "surface": surface,
           "source_path": str(source), "source_bytes": len(data), "source_sha256": sha(data),
           "interaction_end": end, "ended_marker": ended, "turns": len(turns),
           "note_sha256": sha(note.encode()), "notes_kept": kept, "notes_rolled_off": rolled}
    cp = warm / "checkpoint.json"
    if cp.exists():  # clean end trigger fired: mark the checkpoint superseded
        c = json.loads(cp.read_text(encoding="utf-8"))
        c.update({"status": "finalized", "finalized_at": row["at"], "finalized_by": iid})
        atomic_write(cp, json.dumps(c, ensure_ascii=False, indent=1), backup=False)
        row["checkpoint_finalized"] = True
    append_line(warm / "capture_ledger.jsonl", json.dumps(row, ensure_ascii=False))
    return row


def checkpoint_once(warm, source, iid, surface, note=None, n=TURNS_DEFAULT):
    warm = Path(warm)
    data = read_source(source, tail=True)
    text = data.decode("utf-8", errors="replace")
    rs = warm / "rolling_summary.md"
    c = {"written_at": now_iso(), "epoch": int(time.time()), "status": "active",
         "interaction_id": iid, "surface": surface, "source_path": str(source),
         "source_tail_sha256": sha(data),
         "in_progress_note": check_note(note) if note else None,
         "rolling_summary": rs.read_text(encoding="utf-8") if rs.exists() else "",
         "last_turns": last_turns(text, n)}
    atomic_write(warm / "checkpoint.json", json.dumps(c, ensure_ascii=False, indent=1), backup=False)
    return c, bool(ENDED_RE.search(text))


def checkpoint(warm, source, iid, surface, note=None, n=TURNS_DEFAULT, every=0, max_minutes=240, stop_file=None):
    start = time.time()
    while True:
        c, ended = checkpoint_once(warm, source, iid, surface, note, n)
        print(f"CHECKPOINT {c['written_at']} {iid}: {len(c['last_turns'])} turns")
        if not every or ended or time.time() - start > max_minutes * 60 or (stop_file and Path(stop_file).exists()):
            if ended:
                print("log shows '# Ended'; checkpoint loop stopped (run capture for the clean close)")
            return 0
        time.sleep(every)


def freshness(warm, threshold_min=FRESH_THRESHOLD_MIN):
    cp = Path(warm) / "checkpoint.json"
    if not cp.exists():
        return {"state": "missing", "age_minutes": None, "threshold_minutes": threshold_min,
                "advice": "no checkpoint; use ai-memory/hot/rolling_summary.md and transcripts/summaries/SUMMARIES.md if present, else recover from a raw log"}
    c = json.loads(cp.read_text(encoding="utf-8"))
    age = round((time.time() - c.get("epoch", 0)) / 60, 1)
    state = "recent" if age <= threshold_min else "stale"
    fin = c.get("status") == "finalized"
    if fin:
        advice = "clean close ran; see ai-memory/hot/rolling_summary.md and transcripts/summaries/SUMMARIES.md"
    elif state == "recent":
        advice = "unclosed interaction; use the checkpoint's last turns and in-progress note"
    else:
        advice = "unclosed and stale; best-effort recover from the newest raw log visible on this surface"
    return {"state": state, "age_minutes": age, "threshold_minutes": threshold_min,
            "status": c.get("status"), "interaction_id": c.get("interaction_id"),
            "written_at": c.get("written_at"), "advice": advice}


def recover(warm, source, iid, surface, n=TURNS_DEFAULT, write=False):
    data = read_source(source, tail=True)
    turns = last_turns(data.decode("utf-8", errors="replace"), n)
    if write and turns:
        write_last_turns(Path(warm), iid, surface, source,
                         turns, "RECOVERED best effort; no closing note was written")
        append_line(Path(warm) / "capture_ledger.jsonl", json.dumps(
            {"at": now_iso(), "kind": "recover", "interaction_id": iid, "surface": surface,
             "source_path": str(source), "source_tail_sha256": sha(data), "turns": len(turns)}, ensure_ascii=False))
    return turns


def read_note(arg):
    if arg is None:
        return None
    return sys.stdin.read() if arg == "-" else Path(arg).read_text(encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--warm-dir", default=str(DEFAULT_WARM))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("capture", "checkpoint", "recover"):
        s = sub.add_parser(name)
        s.add_argument("--source", required=True, help="raw log or chat excerpt (read-only)")
        s.add_argument("--id", required=True, help="interaction id, e.g. call-2026-11-15-04.txt or chat-2026-11-15-1014")
        s.add_argument("--surface", default="unknown", help="voice-pc, grokbot-chat, iphone, ...")
        s.add_argument("--turns", type=int, default=TURNS_DEFAULT)
        if name == "capture":
            s.add_argument("--note", required=True, help="Iris's short note: file path or - for stdin")
        if name == "checkpoint":
            s.add_argument("--note", help="optional in-progress note (file or -)")
            s.add_argument("--every", type=int, default=0, help=f"repeat every N seconds (suggested {CHECKPOINT_EVERY_S})")
            s.add_argument("--max-minutes", type=int, default=240)
            s.add_argument("--stop-file")
        if name == "recover":
            s.add_argument("--write", action="store_true", help="save to last_turns.md (labeled RECOVERED)")
    s = sub.add_parser("freshness")
    s.add_argument("--threshold-min", type=float, default=FRESH_THRESHOLD_MIN)
    a = ap.parse_args()
    warm = Path(a.warm_dir)
    if a.cmd == "capture":
        print(json.dumps(capture(warm, a.source, a.id, a.surface, read_note(a.note), a.turns), indent=1))
        return 0
    if a.cmd == "checkpoint":
        return checkpoint(warm, a.source, a.id, a.surface, read_note(a.note), a.turns, a.every, a.max_minutes, a.stop_file)
    if a.cmd == "freshness":
        r = freshness(warm, a.threshold_min)
        print(json.dumps(r, indent=1))
        return {"recent": 0, "stale": 1, "missing": 2}[r["state"]]
    t = recover(warm, a.source, a.id, a.surface, a.turns, a.write)
    print(turns_block(t), end="")
    return 0 if t else 3


if __name__ == "__main__":
    sys.exit(main())
