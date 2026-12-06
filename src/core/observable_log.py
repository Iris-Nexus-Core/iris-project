#!/usr/bin/env python3
"""Observable-layer interaction log for Iris (v1, November 15, 2026). Stdlib only, text only.

Purpose: record, for each interaction, only what can be observed from outside: Drayden's
prompt (verbatim or a gist), Iris's reply, tasks fired, tools called, files touched (path,
size and sha256, never contents), messages sent, and the timing between steps. Model
internals (activations, attention) are not accessible and are not attempted. Over many
interactions this becomes raw material for the inference-testing loop. Full rules and the
schema: ai-memory/observable/README.md.

Folder (default /workspace/iris/ai-memory/observable, override with --dir or IRIS_OBS_DIR):
  interactions/YYYY-MM-DD.jsonl   append-only; one finished interaction record per line
  open/<id>.json                  working copy of an interaction in progress (removed at end)

Subcommands:
  start     open an interaction:            start --id chat-2026-11-15-1030 --surface grokbot-chat
  step      add one step:                   step --id ... --type prompt --text "..." | --gist "..."
                                            step --id ... --type file_write --path /x/y.md
                                            step --id ... --type task_fired --name "build observable log"
  end       close it and append the record: end --id ...
  backfill  build a record from an archived call log (read-only), optional turns.jsonl sidecar:
                                            backfill --log raw/call-2026-11-15-04.txt [--sidecar f.turns.jsonl]
  show      print the newest records' headline facts (no step text)
"""
import argparse, difflib, hashlib, json, os, re, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "iris.observable.v1"
SCHEMA_VERSION = 1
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
DEFAULT_DIR = Path(os.environ.get("IRIS_OBS_DIR", str((PROJECT_ROOT or Path(__file__).resolve().parent) / "ai-memory" / "observable")))
STEP_TYPES = ("prompt", "reply", "task_fired", "task_done", "file_read", "file_write", "tool_call", "send", "note")
TEXT_MAX_CHARS = 4000        # per step text
GIST_MAX_CHARS = 500
MAX_STEPS = 3000             # per interaction record
ECHO_WINDOW_S = 20
ECHO_MIN_RATIO = 0.7
STAMP = r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M \w+"
LINE_RE = re.compile(rf"^({STAMP})\s+(You|Bot|Them|System):\s?(.*)$")
ENDED_RE = re.compile(rf"^# Ended ({STAMP})", re.M)
SPEAKER_TYPE = {"You": "prompt", "Them": "prompt", "Bot": "reply", "System": "note"}


def now_dt():
    return datetime.now().astimezone()


def iso(d):
    return d.isoformat(timespec="milliseconds")


def parse_stamp(s):
    # "2026-11-15 9:15:50 AM MST" -> aware datetime in the box zone (MST = UTC-7, no DST)
    d = datetime.strptime(" ".join(s.split()[:3]), "%Y-%m-%d %I:%M:%S %p")
    if s.split()[-1] == "MST":
        return d.replace(tzinfo=timezone(timedelta(hours=-7)))
    return d.astimezone()  # other labels: assume the machine's local zone


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    n = 0
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def append_record(base, rec):
    day = rec["started_at"][:10]
    path = Path(base) / "interactions" / f"{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())
    return path, len(line.encode())


# ---------------- output-shape features (cheap, honest, recomputable) ----------------

def shape(text):
    if text is None:
        return None
    lines = text.splitlines()
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    return {
        "chars": len(text),
        "words": len(text.split()),
        "sentences": len(sentences),
        "questions": text.count("?"),
        "exclamations": text.count("!"),
        "list_lines": sum(bool(re.match(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", l)) for l in lines),
        "heading_lines": sum(bool(re.match(r"^\s*#{1,6}\s", l)) for l in lines),
        "has_number": bool(re.search(r"\d", text)),
    }


def clip(text, cap):
    if text is None:
        return None, False
    return (text, False) if len(text) <= cap else (text[:cap], True)


# ---------------- step building ----------------

def make_step(typ, at, text=None, text_mode=None, **extra):
    if typ not in STEP_TYPES:
        raise SystemExit(f"REFUSED: unknown step type {typ}; allowed: {', '.join(STEP_TYPES)}")
    s = {"type": typ, "at": iso(at)}
    if text is not None:
        cap = GIST_MAX_CHARS if text_mode == "gist" else TEXT_MAX_CHARS
        t, cut = clip(text, cap)
        s.update({"text": t, "text_mode": text_mode or "verbatim", "text_truncated": cut,
                  "text_sha256": sha_bytes(text.encode()), "shape": shape(text)})
    for k, v in extra.items():
        if v is not None:
            s[k] = v
    return s


def finalize(rec):
    """Order-preserving: compute deltas and latencies from the step timestamps."""
    steps = rec["steps"]
    t0 = datetime.fromisoformat(rec["started_at"])
    prev, last_prompt = None, None
    for i, s in enumerate(steps):
        t = datetime.fromisoformat(s["at"])
        s["i"] = i
        s["delta_start_ms"] = int((t - t0).total_seconds() * 1000)
        s["delta_prev_ms"] = None if prev is None else int((t - prev).total_seconds() * 1000)
        if s["type"] == "prompt" and not s.get("echo_suspect"):
            last_prompt = t
        if s["type"] == "reply" and last_prompt is not None:
            s["latency_from_prompt_ms"] = int((t - last_prompt).total_seconds() * 1000)
        prev = t
    counts = {}
    for s in steps:
        counts[s["type"]] = counts.get(s["type"], 0) + 1
    rec["counts"] = counts
    rec["echo_suspect_steps"] = sum(bool(s.get("echo_suspect")) for s in steps)
    rec["non_monotonic_steps"] = sum(1 for s in steps if (s["delta_prev_ms"] or 0) < 0)
    if rec.get("ended_at"):
        rec["duration_ms"] = int((datetime.fromisoformat(rec["ended_at"]) - t0).total_seconds() * 1000)
    return rec


def new_record(iid, surface, origin, started):
    return {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "interaction_id": iid,
            "surface": surface, "origin": origin, "started_at": iso(started), "ended_at": None,
            "recorded_at": iso(now_dt()), "steps": [], "steps_dropped": 0}


# ---------------- live mode: start / step / end ----------------

def open_path(base, iid):
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", iid)
    return Path(base) / "open" / f"{safe}.json"


def cmd_start(base, iid, surface):
    p = open_path(base, iid)
    if p.exists():
        raise SystemExit(f"REFUSED: {iid} is already open ({p}); end it first.")
    atomic_write(p, json.dumps(new_record(iid, surface, "live", now_dt()), ensure_ascii=False))
    print(f"STARTED {iid} -> {p}")


def cmd_step(base, iid, typ, text=None, gist=None, name=None, path=None, status=None, target=None):
    p = open_path(base, iid)
    if not p.exists():
        raise SystemExit(f"REFUSED: {iid} is not open; run start first.")
    rec = json.loads(p.read_text(encoding="utf-8"))
    extra = {"name": name, "status": status, "target": target}
    if path:
        fp = Path(path)
        extra["path"] = str(fp.resolve())
        if fp.is_file():
            extra["sha256"], extra["bytes"] = sha_file(fp)   # hash only, never contents
        else:
            extra["missing"] = True
    t, mode = (gist, "gist") if gist is not None else (text, "verbatim" if text is not None else None)
    if len(rec["steps"]) >= MAX_STEPS:
        rec["steps_dropped"] += 1
    else:
        rec["steps"].append(make_step(typ, now_dt(), t, mode, **extra))
    atomic_write(p, json.dumps(rec, ensure_ascii=False))
    print(f"STEP {len(rec['steps'])} {typ} {iid}")


def cmd_end(base, iid):
    p = open_path(base, iid)
    if not p.exists():
        raise SystemExit(f"REFUSED: {iid} is not open.")
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec["ended_at"] = iso(now_dt())
    rec["recorded_at"] = iso(now_dt())
    out, n = append_record(base, finalize(rec))
    p.unlink()  # the working copy is superseded by the appended record
    print(f"RECORDED {iid}: {len(rec['steps'])} steps, {n} bytes -> {out}")


# ---------------- backfill from an archived call log (read-only) ----------------

def norm(t):
    return re.sub(r"[^a-z0-9 ]+", "", t.lower()).split()


def echo_match(you, bot):
    a, b = " ".join(norm(you)), " ".join(norm(bot))
    if not a or not b:
        return 0.0
    if len(a.split()) < 3:
        return 1.0 if a in b and len(a) >= 6 else 0.0
    m = difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return m.size / len(a)


def load_sidecar(path):
    rows = {}
    if not path:
        return rows, None
    data = Path(path).read_bytes()
    for line in data.decode("utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rows.setdefault((r.get("start_log"), r.get("speaker"), r.get("text")), r)
    return rows, sha_bytes(data)


def backfill(base, log, iid=None, surface="voice-pc", sidecar=None, dry=False):
    log = Path(log)
    data = log.read_bytes()                       # read-only
    text = data.decode("utf-8", errors="replace")
    side, side_sha = load_sidecar(sidecar)
    lines = []
    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if m:
            st, spk, body = m.groups()
            r = side.get((st, spk, body))
            at = datetime.fromisoformat(r["start"]).astimezone() if r and r.get("start") else parse_stamp(st)
            lines.append({"stamp": st, "at": at, "speaker": spk, "text": body,
                          "duration_s": r.get("duration_s") if r else None})
    if not lines:
        raise SystemExit(f"REFUSED: no speaker lines in {log}")
    # flag echo-suspect lines: a You line that largely repeats a nearby Bot line (mic picks up Iris)
    bots = [(i, l) for i, l in enumerate(lines) if l["speaker"] == "Bot"]
    for l in lines:
        if l["speaker"] != "You":
            continue
        best = max(((echo_match(l["text"], b["text"]), j) for j, b in bots
                    if abs((b["at"] - l["at"]).total_seconds()) <= ECHO_WINDOW_S), default=(0, None))
        l["echo"] = best[0] >= ECHO_MIN_RATIO
        l["echo_ratio"] = round(best[0], 2)
    # group consecutive lines with the same speaker and echo flag into one step (lines kept verbatim)
    groups = []
    for l in lines:
        key = (l["speaker"], l.get("echo", False))
        if groups and groups[-1]["key"] == key:
            groups[-1]["lines"].append(l)
        else:
            groups.append({"key": key, "lines": [l]})
    end_m = ENDED_RE.search(text)
    started = lines[0]["at"]
    rec = new_record(iid or log.name, surface, "backfill", started)
    rec["ended_at"] = iso(parse_stamp(end_m.group(1)) if end_m else max(l["at"] for l in lines))
    rec["source"] = {"log_path": str(log.resolve()), "log_sha256": sha_bytes(data), "log_bytes": len(data),
                     "sidecar_path": str(Path(sidecar).resolve()) if sidecar else None,
                     "sidecar_sha256": side_sha, "ended_marker": bool(end_m),
                     "timing": "sidecar where matched, else log stamps (1 s resolution)"}
    for g in groups:
        spk, echo = g["key"]
        ls = g["lines"]
        durs = [l["duration_s"] for l in ls if l["duration_s"] is not None]
        extra = {"speaker": spk, "lines": len(ls),
                 "speech_s": round(sum(durs), 3) if durs else None}
        if echo:
            extra.update({"echo_suspect": True, "echo_ratio_min": min(l["echo_ratio"] for l in ls)})
        step = make_step(SPEAKER_TYPE[spk], ls[0]["at"], "\n".join(l["text"] for l in ls), "verbatim", **extra)
        if len(rec["steps"]) >= MAX_STEPS:
            rec["steps_dropped"] += 1
        else:
            rec["steps"].append(step)
    rec = finalize(rec)
    if dry:
        return rec, None, None
    day = Path(base) / "interactions" / f"{rec['started_at'][:10]}.jsonl"
    if day.exists():
        for line in day.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("interaction_id") == rec["interaction_id"] and r.get("source", {}).get("log_sha256") == rec["source"]["log_sha256"] \
                    and r.get("source", {}).get("sidecar_sha256") == side_sha:
                return rec, None, "already recorded (same log and sidecar hash)"
    out, n = append_record(base, rec)
    return rec, out, n


def headline(rec):
    return (f"{rec['interaction_id']} | {rec['origin']} | {rec['surface']} | {rec['started_at']} -> {rec['ended_at']} | "
            f"steps {len(rec['steps'])} {rec['counts']} | echo-suspect {rec['echo_suspect_steps']} | "
            f"out-of-order {rec['non_monotonic_steps']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("--id", required=True); s.add_argument("--surface", default="unknown")
    s = sub.add_parser("step"); s.add_argument("--id", required=True); s.add_argument("--type", required=True, choices=STEP_TYPES)
    g = s.add_mutually_exclusive_group(); g.add_argument("--text"); g.add_argument("--text-file"); g.add_argument("--gist")
    s.add_argument("--name"); s.add_argument("--path"); s.add_argument("--status"); s.add_argument("--target")
    s = sub.add_parser("end"); s.add_argument("--id", required=True)
    s = sub.add_parser("backfill"); s.add_argument("--log", required=True); s.add_argument("--sidecar")
    s.add_argument("--id"); s.add_argument("--surface", default="voice-pc"); s.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("show"); s.add_argument("--last", type=int, default=5)
    a = ap.parse_args()
    base = Path(a.dir)
    if a.cmd == "start":
        cmd_start(base, a.id, a.surface)
    elif a.cmd == "step":
        text = Path(a.text_file).read_text(encoding="utf-8") if a.text_file else a.text
        cmd_step(base, a.id, a.type, text, a.gist, a.name, a.path, a.status, a.target)
    elif a.cmd == "end":
        cmd_end(base, a.id)
    elif a.cmd == "backfill":
        rec, out, n = backfill(base, a.log, a.id, a.surface, a.sidecar, a.dry_run)
        print(headline(rec))
        print(f"RECORDED -> {out} ({n} bytes)" if out else f"NOT WRITTEN: {n or 'dry run'}")
    else:
        recs = []
        for f in sorted((base / "interactions").glob("*.jsonl")):
            recs += [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        for r in recs[-a.last:]:
            print(headline(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
