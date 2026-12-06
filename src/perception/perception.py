#!/usr/bin/env python3
"""Perception store and pull tool (box side). Perception has its own channel; nothing is auto-injected.

What counts as perception here: anything derived from the bidirectional audio capture rather
than from what was said to and by Iris: the turn-timing and hold sidecars, raw-audio pointers
(the Opus files stay on the PC; only their paths are indexed, never copied), the capture's
source labels (which mic, which app the bot side came from), echo flags (mic lines that are
Iris's own voice heard back), the mm-artifact log, the stall and interruption ledgers, the
observable-layer records and the written voice-profile description. No voiceprints exist or
are stored.

The context path (HOT_START, the near-field digest, warm/last_turns.md, SUMMARIES) does not
ingest any of this while perception_split.enabled is true (config/perception_split.json).
Iris decides when to spend effort pulling it, at the frequency and quality she sets in
prefs.json. Gaps are fine: perception is not used for efficiency.

Store: /workspace/iris/perception/   (PERCEPTION_HOME overrides; tests use it)
  index.jsonl          one row per indexed artifact (kind, call, path, location, bytes, sha256)
  MANIFEST.json        counts per kind, sources scanned, build time, flag state
  derived/echo/<call>.echo.jsonl   echo-suspect mic lines per call (derived; raw logs untouched)
  prefs.json           Iris's pull preferences (she edits them; nothing reads them to inject)
  pulls.jsonl          append-only record of each pull (when, what, how much)

Commands:
  perception.py status                         flag, index counts, prefs, last pull, whether a pull is due
  perception.py index                          (re)build the index and the derived echo flags. Read-only on sources.
  perception.py pull [--since T|last] [--call STEM] [--quality low|standard|full] [--kind K ...] [--max-bytes N]
                                               print a bounded perception view on demand; logs the pull
  perception.py prefs show | prefs set k=v ... Iris's preferences (auto_inject cannot be turned on)
  perception.py due                            advisory: is a pull due under prefs? (never an error; gaps OK)
  perception.py audit-context [--strict]       look for perception data in the context-path files
Sources root: /workspace/iris (PERCEPTION_OPENTRAIN_ROOT overrides; tests use it).
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse, hashlib, json, os, re, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import perception_flag as pf  # noqa: E402

PHX = timezone(timedelta(hours=-7), "MST")
QUALITIES = ("low", "standard", "full")
KINDS = ("capture_meta", "audio_pointer", "echo_flags", "turns_sidecar", "holds_sidecar", "observable",
         "mm_artifact_log", "stall_ledger", "interruption_ledger", "voice_profile_doc")
PULL_MODES = ("on_demand", "at_close_out", "every_n_calls")
DEFAULT_PREFS = {
    "_comment": "Iris's perception pull preferences. She sets them with `perception.py prefs set k=v`. "
                "Nothing reads this file to push perception into context; it only shapes what a pull returns "
                "and whether `due` says a pull is due. Gaps are allowed.",
    "pull_mode": "on_demand",
    "every_n_calls": 3,
    "default_quality": "low",
    "max_bytes": 4000,
    "kinds": ["capture_meta", "echo_flags", "holds_sidecar", "audio_pointer"],
    "gaps_ok": True,
    "auto_inject": False,
    "updated_at": None,
    "updated_by": None,
}
CALL_RE = re.compile(r"^call-\d{4}-\d{2}-\d{2}-\d{2}\.txt$")
PC_APP = "C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\"


def home():
    return Path(os.environ.get("PERCEPTION_HOME", str(Path(__file__).resolve().parent)))


def ot():
    return Path(os.environ.get("PERCEPTION_OPENTRAIN_ROOT", str(PROJECT_ROOT)))


def now():
    return datetime.now(PHX)


def stamp(d=None):
    d = d or now()
    return d.strftime("%Y-%m-%d ") + d.strftime("%I:%M %p").lstrip("0") + " MST"


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.with_name(path.name + ".prev").write_bytes(path.read_bytes())
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ---------------- sources ----------------

def raw_logs():
    raw = ot() / "ai-memory/transcripts/raw"
    return sorted(p for p in raw.glob("call-*.txt") if CALL_RE.match(p.name)) if raw.exists() else []


def app_agent_lines():
    """Agent turns from the app's call records: [(naive Phoenix datetime, text)]. Used only as an echo reference."""
    out = []
    d = ot() / "ai-memory/transcripts/raw/legacy/app-voice-calls"
    for p in sorted(d.glob("call-*.json")) if d.exists() else []:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for t in rec.get("turns") or []:
            if t.get("speaker") == "agent" and t.get("atMs") and t.get("text"):
                at = datetime.fromtimestamp(t["atMs"] / 1000, PHX).replace(tzinfo=None)
                out.append((at, t["text"]))
    return out


def header_meta(text):
    head = [l for l in text.splitlines()[:14] if l.startswith("#")]
    meta = {"title": None, "mic": None, "bot_source": None, "started": None, "ended": None, "audio": []}
    for l in head:
        if l.startswith("# Call capture log"):
            meta["title"] = l[2:].strip()
        elif l.startswith("# You:"):
            meta["mic"] = l[6:].strip()
        elif l.startswith("# Them:") or l.startswith("# Bot:"):
            meta["bot_source"] = l.split(":", 1)[1].strip()
        elif l.startswith("# Started"):
            meta["started"] = l[9:].strip()
        elif l.lower().startswith("# raw audio kept"):
            meta["audio"] = [a.strip() for a in l.split(":", 1)[1].split(",") if a.strip().lower().endswith(".opus")]
    m = re.search(r"^# Ended (.*)$", text, re.M)
    meta["ended"] = m.group(1).strip() if m else None
    return meta


def call_stem(name):
    return name[:-4] if name.endswith(".txt") else name


def file_row(kind, path, call=None, **extra):
    p = Path(path)
    row = {"kind": kind, "call": call, "path": str(p), "location": "box",
           "bytes": p.stat().st_size, "sha256": sha(p),
           "mtime": datetime.fromtimestamp(p.stat().st_mtime, PHX).isoformat(timespec="seconds")}
    row.update(extra)
    return row


def hold_stats(path):
    holds, longest, mutual, longest_mutual, n = 0, 0.0, 0, 0.0, 0
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        n += 1
        if e.get("event") == "hold_end":
            holds += 1
            longest = max(longest, float(e.get("held_s") or 0))
        elif e.get("event") == "mutual_silence_end":
            mutual += 1
            longest_mutual = max(longest_mutual, float(e.get("held_s") or 0))
    return {"events": n, "holds": holds, "longest_hold_s": round(longest, 1),
            "mutual_silences": mutual, "longest_mutual_silence_s": round(longest_mutual, 1)}


def build_index():
    rows, H = [], home()
    agent_ref = app_agent_lines()
    side = ot() / "ai-memory/transcripts/incoming/sidecars"
    echo_dir = H / "derived/echo"
    echo_dir.mkdir(parents=True, exist_ok=True)
    for p in raw_logs():
        text = p.read_text(encoding="utf-8", errors="replace")
        stem = call_stem(p.name)
        meta = header_meta(text)
        lines = pf.parse_log_lines(text)
        spk = {s: sum(1 for r in lines if r[2] == s) for s in ("You", "Bot", "Them")}
        times = [r[1] for r in lines if r[1]]
        lo, hi = (min(times), max(times)) if times else (None, None)
        ref = [(t, x) for t, x in agent_ref if lo and lo - timedelta(minutes=2) <= t <= hi + timedelta(minutes=2)]
        found = pf.echo_lines(text, ref)
        by_no = {r[0]: r for r in lines}
        mic_lines = sum(1 for r in lines if r[2] == "You" and len(pf.words(r[3])) >= pf.MIN_WORDS)
        echo_rows = [{"call": stem, "line": i, "at": by_no[i][1].isoformat() if by_no[i][1] else None,
                      "ratio": r, "text": by_no[i][3]} for i, r in sorted(found.items())]
        ep = echo_dir / f"{stem}.echo.jsonl"
        ep.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in echo_rows), encoding="utf-8")
        agent_lines = spk["Bot"] + spk["Them"]
        rows.append(file_row("capture_meta", p, stem, title=meta["title"], mic=meta["mic"], bot_source=meta["bot_source"],
                             started=meta["started"], ended=meta["ended"], you_lines=spk["You"], agent_lines=agent_lines,
                             first=lo.isoformat() if lo else None, last=hi.isoformat() if hi else None,
                             agent_side_thin=bool(spk["You"] >= 10 and agent_lines * 10 < spk["You"]),
                             note="raw transcript is the source; indexed read-only, never edited"))
        rows.append(file_row("echo_flags", ep, stem, echo_lines=len(echo_rows), mic_lines_3plus=mic_lines,
                             echo_pct=round(100 * len(echo_rows) / max(mic_lines, 1), 1),
                             app_reference_lines=len(ref), derived=True))
        for a in meta["audio"]:
            rows.append({"kind": "audio_pointer", "call": stem, "path": PC_APP + a.replace("/", "\\"), "location": "pc",
                         "copied": False, "note": "Opus audio stays on the PC; only the path is indexed"})
        for suf, kind in ((".turns.jsonl", "turns_sidecar"), (".holds.jsonl", "holds_sidecar")):
            sp = side / f"{stem}{suf}"
            if sp.exists():
                extra = hold_stats(sp) if kind == "holds_sidecar" else {
                    "rows": sum(1 for _ in sp.open(encoding="utf-8", errors="replace"))}
                rows.append(file_row(kind, sp, stem, **extra))
    singles = (("observable", "ai-memory/observable/interactions", "*.jsonl"),
               ("mm_artifact_log", "jobs/mm-artifact", "MM_ARTIFACT_LOG.md"),
               ("stall_ledger", "ai-memory", "stall_events.jsonl"),
               ("interruption_ledger", "ai-memory", "interruption_pass_ledger.jsonl"),
               ("voice_profile_doc", "ai-memory", "Voice_Profile_Drayden.md"))
    for kind, d, pat in singles:
        for p in sorted((ot() / d).glob(pat)) if (ot() / d).exists() else []:
            rows.append(file_row(kind, p))
    write_atomic(H / "index.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    counts = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    calls = sorted({r["call"] for r in rows if r.get("call")})
    manifest = {"schema": "perception_index/1", "built_at": now().isoformat(timespec="seconds"),
                "split_enabled": pf.enabled(), "counts": counts, "calls": len(calls),
                "newest_call": calls[-1] if calls else None, "opentrain_root": str(ot()),
                "rules": ["raw transcripts are read only, never edited", "audio stays on the PC (pointers only)",
                          "no voiceprints", "nothing here is auto-injected into context"]}
    write_atomic(H / "MANIFEST.json", json.dumps(manifest, indent=2) + "\n")
    return rows, manifest


def load_index():
    p = home() / "index.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ---------------- prefs ----------------

def load_prefs():
    p = home() / "prefs.json"
    prefs = dict(DEFAULT_PREFS)
    if p.exists():
        try:
            prefs.update(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            pass
    prefs["auto_inject"] = False  # locked: perception is pulled, never pushed
    return prefs


def set_prefs(pairs, who="iris"):
    prefs = load_prefs()
    for kv in pairs:
        if "=" not in kv:
            raise SystemExit(f"REFUSED: '{kv}' is not key=value")
        k, v = kv.split("=", 1)
        k, v = k.strip(), v.strip()
        if k == "auto_inject":
            raise SystemExit("REFUSED: auto_inject stays false. Perception is pulled when Iris chooses, never pushed into context.")
        if k == "pull_mode" and v not in PULL_MODES:
            raise SystemExit(f"REFUSED: pull_mode must be one of {', '.join(PULL_MODES)}")
        if k == "default_quality" and v not in QUALITIES:
            raise SystemExit(f"REFUSED: default_quality must be one of {', '.join(QUALITIES)}")
        if k in ("every_n_calls", "max_bytes"):
            v = int(v)
            if v < 1:
                raise SystemExit(f"REFUSED: {k} must be at least 1")
        elif k == "gaps_ok":
            v = pf._parse(v)
            if v is None:
                raise SystemExit("REFUSED: gaps_ok must be true or false")
        elif k == "kinds":
            v = [x.strip() for x in v.split(",") if x.strip()]
            bad = [x for x in v if x not in KINDS]
            if bad:
                raise SystemExit(f"REFUSED: unknown kinds {bad}; known: {', '.join(KINDS)}")
        elif k not in DEFAULT_PREFS or k.startswith("_") or k in ("updated_at", "updated_by"):
            raise SystemExit(f"REFUSED: unknown preference '{k}'")
        prefs[k] = v
    prefs["updated_at"] = now().isoformat(timespec="seconds")
    prefs["updated_by"] = who
    write_atomic(home() / "prefs.json", json.dumps(prefs, indent=2) + "\n")
    return prefs


# ---------------- pull ----------------

def parse_since(s):
    if not s:
        return None
    if s == "last":
        lp = last_pull()
        return datetime.fromisoformat(lp["at"]) if lp else None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=PHX)
        except ValueError:
            continue
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=PHX)
    except ValueError:
        raise SystemExit(f"REFUSED: cannot read --since '{s}' (use 2026-11-18 09:00, an ISO time, or 'last')")


def last_pull():
    p = home() / "pulls.jsonl"
    if not p.exists():
        return None
    lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else None


def _call_time(r):
    t = r.get("last") or r.get("first")
    return datetime.fromisoformat(t).replace(tzinfo=PHX) if t else None


def pull(since=None, call=None, quality=None, kinds=None, max_bytes=None, log=True):
    prefs = load_prefs()
    quality = quality or prefs["default_quality"]
    if quality not in QUALITIES:
        raise SystemExit(f"REFUSED: quality must be one of {', '.join(QUALITIES)}")
    kinds = kinds or prefs["kinds"]
    max_bytes = int(max_bytes or prefs["max_bytes"])
    idx = load_index()
    if not idx:
        return "# Perception pull: the index is empty. Run `perception.py index` first (gaps are fine).\n", {}
    since_d = parse_since(since)
    metas = [r for r in idx if r["kind"] == "capture_meta"]
    if call:
        metas = [r for r in metas if call in (r.get("call") or "")]
    if since_d:
        metas = [r for r in metas if _call_time(r) is not None and _call_time(r) >= since_d]
    by = {}
    for r in idx:
        if r.get("call"):
            by.setdefault(r["call"], {}).setdefault(r["kind"], []).append(r)
    out = [f"# Perception pull ({quality}) {stamp()} | calls {len(metas)} | kinds {','.join(kinds)} | "
           f"pulled on request; not part of the context path"]
    for m in metas:
        c = m["call"]
        k = by.get(c, {})
        e = (k.get("echo_flags") or [{}])[0]
        h = (k.get("holds_sidecar") or [{}])[0]
        parts = [f"{c}: {m.get('first', '?')[11:16] if m.get('first') else '?'}-{m.get('last', '?')[11:16] if m.get('last') else '?'}",
                 f"mic {m.get('you_lines')} / agent {m.get('agent_lines')}"]
        if "echo_flags" in kinds and e:
            parts.append(f"echo {e.get('echo_lines', 0)} ({e.get('echo_pct', 0)}%)")
        if "holds_sidecar" in kinds and h:
            parts.append(f"holds {h.get('holds')} (longest {h.get('longest_hold_s')} s), mutual silences "
                         f"{h.get('mutual_silences')} (longest {h.get('longest_mutual_silence_s')} s)")
        if "audio_pointer" in kinds:
            parts.append(f"audio on PC: {len(k.get('audio_pointer', []))}")
        if "capture_meta" in kinds:
            if m.get("agent_side_thin"):
                parts.append(f"AGENT SIDE THIN (source: {(m.get('bot_source') or '?')[:40]})")
        out.append("- " + " | ".join(parts))
        if quality in ("standard", "full"):
            if "capture_meta" in kinds:
                out.append(f"    mic: {(m.get('mic') or '?')[:70]} | agent side: {(m.get('bot_source') or '?')[:70]}")
            if "echo_flags" in kinds and e.get("path") and Path(e["path"]).exists():
                rows = [json.loads(l) for l in Path(e["path"]).read_text(encoding="utf-8").splitlines() if l.strip()]
                lim = len(rows) if quality == "full" else 5
                for r in rows[:lim]:
                    out.append(f"    echo L{r['line']} {(r.get('at') or '')[11:19]} ({r['ratio']}): {r['text'][:90 if quality == 'standard' else 200]}")
                if len(rows) > lim:
                    out.append(f"    ... {len(rows) - lim} more echo lines (quality full, or {e['path']})")
            if quality == "full" and "audio_pointer" in kinds:
                for a in k.get("audio_pointer", []):
                    out.append(f"    audio (PC, not copied): {a['path']}")
            if quality == "full" and "turns_sidecar" in kinds:
                for t in k.get("turns_sidecar", []):
                    out.append(f"    turns sidecar: {t['path']} ({t.get('rows')} rows)")
    if any(x in kinds for x in ("observable", "mm_artifact_log", "stall_ledger", "interruption_ledger", "voice_profile_doc")):
        for r in idx:
            if r["kind"] in kinds and not r.get("call"):
                out.append(f"- {r['kind']}: {r['path']} ({r['bytes']} B, {r['mtime'][:16]})")
    text = "\n".join(out) + "\n"
    truncated = False
    if len(text.encode()) > max_bytes:
        cut = text.encode()[:max_bytes].decode("utf-8", "ignore").rsplit("\n", 1)[0]
        text = cut + f"\n# ... cut at max_bytes {max_bytes}; narrow with --call/--since or raise max_bytes. Gaps are fine.\n"
        truncated = True
    rec = {"at": now().isoformat(timespec="seconds"), "quality": quality, "since": since, "call": call,
           "kinds": kinds, "calls": len(metas), "bytes": len(text.encode()), "truncated": truncated}
    if log:
        with open(home() / "pulls.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    return text, rec


def due():
    prefs, lp = load_prefs(), last_pull()
    idx = load_index()
    calls = sorted({r["call"] for r in idx if r["kind"] == "capture_meta"})
    since = datetime.fromisoformat(lp["at"]) if lp else None
    new = [c for c in calls if not since or any(
        (_call_time(r) or since) > since for r in idx if r["kind"] == "capture_meta" and r["call"] == c)]
    mode = prefs["pull_mode"]
    if mode == "on_demand":
        msg, is_due = "on_demand: pull only when Iris wants to; nothing is due", False
    elif mode == "every_n_calls":
        is_due = len(new) >= int(prefs["every_n_calls"])
        msg = f"every_n_calls={prefs['every_n_calls']}: {len(new)} new call(s) since the last pull -> {'due' if is_due else 'not due'}"
    else:
        is_due = bool(new)
        msg = f"at_close_out: {len(new)} new call(s) since the last pull -> {'due' if is_due else 'not due'}"
    return is_due, msg + " (advisory; skipping a pull is fine)"


# ---------------- audit ----------------

# 2026-11-28 9:03 PM MST (Drayden, live call): stale near_field_digest.pc.txt and warm/last_turns.md removed from the
# watch list (files left on disk). Live layers not added; that was not asked.
CONTEXT_FILES = ("ai-memory/hot/HOT_START.txt", "ai-memory/hot/where_we_are.md", "ai-memory/hot/present_shape.md")
# 2026-11-28 (call 5221603d): warm/rolling_summary.md retired from this list; the live summary is hot/rolling_summary.md.
SIDECAR_SHAPES = re.compile(r'"(duration_s|samples|rate_hz|hold_start|held_s|mutual_silence_\w+|t_offset_s)"\s*:|silence_gate/1')
OPUS = re.compile(r"[\w\\/.-]+\.opus\b", re.I)
DIGEST_LINE = re.compile(rf"^({pf.STAMP_RE})(?: \w+)?\s+(Drayden|You):\s?(.*)$")


def audit_context(files=None):
    """For each context-path file: sidecar-shaped data, audio paths, and lines attributed to Drayden that
    match agent speech nearby (Iris's own words heard by the mic). Uses raw-log Bot lines + app agent turns."""
    agent = app_agent_lines()
    for p in raw_logs():
        for _, t, s, x, _ in pf.parse_log_lines(p.read_text(encoding="utf-8", errors="replace")):
            if s in pf.AGENT_SPEAKERS:
                agent.append((t, x))
    report = []
    for rel in files or CONTEXT_FILES:
        p = Path(rel) if Path(rel).is_absolute() else ot() / rel
        if not p.exists():
            report.append({"file": str(p), "exists": False})
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        echo = []
        for line in text.splitlines():
            m = DIGEST_LINE.match(line.strip())
            if m:
                flag, r = pf.is_echo(m.group(3), pf.parse_stamp(m.group(1)), agent)
                if flag:
                    echo.append({"at": m.group(1), "ratio": r, "text": m.group(3)[:100]})
        report.append({"file": str(p), "exists": True, "bytes": len(text.encode()),
                       "sidecar_fragments": len(SIDECAR_SHAPES.findall(text)),
                       "audio_paths": len(OPUS.findall(text)), "echo_attributed_to_drayden": len(echo),
                       "echo_examples": echo[:4]})
    return report


# ---------------- CLI ----------------

def status():
    m = home() / "MANIFEST.json"
    man = json.loads(m.read_text(encoding="utf-8")) if m.exists() else {}
    lp = last_pull()
    print(f"perception_split.enabled = {str(pf.enabled()).lower()} (file: {pf.config_path()})")
    print(f"store: {home()}")
    print(f"index: built {man.get('built_at', 'never')}; calls {man.get('calls', 0)}; newest {man.get('newest_call')}; counts {man.get('counts', {})}")
    p = load_prefs()
    print(f"prefs: pull_mode={p['pull_mode']} every_n_calls={p['every_n_calls']} default_quality={p['default_quality']} "
          f"max_bytes={p['max_bytes']} kinds={','.join(p['kinds'])} gaps_ok={p['gaps_ok']} auto_inject=false (locked)")
    print(f"last pull: {lp['at'] + ' (' + lp['quality'] + ', ' + str(lp['calls']) + ' calls)' if lp else 'none yet'}")
    print("due: " + due()[1])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Perception store and pull tool (pulled on request; never auto-injected).")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status"); sub.add_parser("index"); sub.add_parser("due")
    s = sub.add_parser("pull")
    s.add_argument("--since"); s.add_argument("--call"); s.add_argument("--quality", choices=QUALITIES)
    s.add_argument("--kind", action="append", choices=KINDS); s.add_argument("--max-bytes", type=int)
    s = sub.add_parser("prefs"); s.add_argument("action", choices=("show", "set")); s.add_argument("pairs", nargs="*")
    s.add_argument("--by", default="iris")
    s = sub.add_parser("audit-context"); s.add_argument("--strict", action="store_true"); s.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "index":
        rows, man = build_index()
        print(f"indexed {len(rows)} artifacts over {man['calls']} calls -> {home() / 'index.jsonl'}; counts {man['counts']}")
        return 0
    if a.cmd == "pull":
        text, _ = pull(a.since, a.call, a.quality, a.kind, a.max_bytes)
        sys.stdout.write(text); return 0
    if a.cmd == "prefs":
        if a.action == "set":
            set_prefs(a.pairs, a.by)
        print(json.dumps(load_prefs(), indent=2)); return 0
    if a.cmd == "due":
        print(due()[1]); return 0
    if a.cmd == "audit-context":
        rep = audit_context(a.files or None)
        leaks = 0
        for r in rep:
            if not r.get("exists"):
                print(f"{r['file']}: missing"); continue
            n = r["sidecar_fragments"] + r["audio_paths"] + r["echo_attributed_to_drayden"]
            leaks += n
            print(f"{r['file']}: sidecar fragments {r['sidecar_fragments']}, audio paths {r['audio_paths']}, "
                  f"echo lines attributed to Drayden {r['echo_attributed_to_drayden']}")
            for e in r["echo_examples"]:
                print(f"    {e['at']} ({e['ratio']}): {e['text']}")
        return 1 if (a.strict and leaks) else 0
    status(); return 0


if __name__ == "__main__":
    sys.exit(main())
