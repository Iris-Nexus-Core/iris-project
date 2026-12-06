#!/usr/bin/env python3
"""Usage: call_gap_check.py [--date YYYY-MM-DD]  (default: today in America/Phoenix). Always exits 0."""
import datetime, glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import call_common as C

def item_ms(o):
    try: return int(datetime.datetime.strptime(o["time"].replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=C.PHX).timestamp() * 1000)
    except Exception: return 0

# --- lean-out Part A, 2026-11-15, directed by Drayden ---
# MERGE per Iris_Systems_Inventory_2026-11-13.md section 6: keep a daily completeness
# check, retarget it at the PC spoken logs (as secured in the durable archive) and,
# secondarily, the app call files; stop loading the retired Call Transcript.txt.
# Read-only on every source; still writes only handoff/gap-report-<date>.md.
ARCHIVE_DIR = os.path.join(C.BASE, "ai-memory", "transcripts")

def ledger_ids():
    """Ledger-only replacement for C.recorded_ids(); does not open Call Transcript.txt."""
    ids = set()
    if os.path.exists(C.LEDGER):
        for line in open(C.LEDGER, encoding="utf-8"):
            try: ids.add(C.norm_id(json.loads(line)["callId"]))
            except Exception: pass
    return ids

def _arch_ms(v):
    try: return int(datetime.datetime.strptime(str(v).replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=C.PHX).timestamp() * 1000)
    except Exception: return 0

def archive_logs(date):
    """PC spoken logs for the date, from transcripts/MANIFEST.jsonl (finals preferred over partial snapshots)."""
    mp = os.path.join(ARCHIVE_DIR, "MANIFEST.jsonl")
    logs = {}
    if not os.path.exists(mp): return logs, False
    for line in open(mp, encoding="utf-8"):
        try: r = json.loads(line)
        except Exception: continue
        if r.get("kind") not in ("final", "partial"): continue
        st = _arch_ms(r.get("call_start"))
        if not st or C.phx_date(st) != date: continue
        name = r.get("name") or os.path.basename(r.get("filename", ""))
        cur = logs.get(name)
        if cur is None or (cur["kind"] == "partial" and (r["kind"] == "final" or str(r.get("copied_at")) > str(cur.get("copied_at")))):
            logs[name] = dict(r, _st=st, _en=_arch_ms(r.get("call_end")) or st)
    sp = os.path.join(ARCHIVE_DIR, "summaries", "SUMMARIES.md")
    summed = set()
    if os.path.exists(sp):
        for line in open(sp, encoding="utf-8"):
            if line.startswith("## "): summed.add(line[3:].split(" |")[0].strip())
    for name, r in logs.items(): r["_summary"] = name in summed
    return logs, True

def pc_log_for(d, logs):
    st, en = d.get("startedAtMs") or 0, d.get("endedAtMs") or d.get("startedAtMs") or 0
    best, key = None, None
    for name, r in logs.items():
        if not st or not (r["_st"] - 120000 <= en and st <= r["_en"] + 120000): continue
        k = (min(en, r["_en"]) - max(st, r["_st"]), -abs(st - r["_st"]))  # most overlap, then nearest start
        if key is None or k > key: best, key = name, k
    return best
# --- end lean-out Part A, 2026-11-15, directed by Drayden ---

def run(date):
    files = {}
    for p in glob.glob(os.path.join(C.VOICE_DIR, "call-*.json")):
        try: d = json.load(open(p, encoding="utf-8"))
        except Exception: continue
        st = d.get("startedAtMs") or 0
        if st and C.phx_date(st) == date:
            files[C.norm_id(d.get("callId") or os.path.basename(p))] = d
    lines = C.capture_lines(date)
    items = {o["entry_id"]: o for o in lines if o.get("type") == "item" and o.get("entry_id")}
    owner = {}
    kept = set()
    for o in lines:
        if o.get("type") == "reconciled" and o.get("call_id"):
            for e in o.get("entry_ids") or []: owner[e] = C.norm_id(o["call_id"])
        if o.get("type") == "kept":
            kept |= set(o.get("entry_ids") or [])
    # items not reconciled: try to place them inside a call file window, else group into live sessions
    live_ids = set(owner.values())
    orphans = []
    for e, o in sorted(items.items(), key=lambda kv: item_ms(kv[1])):
        if e in owner: continue
        t = item_ms(o); hit = None
        for cid, d in files.items():
            if (d.get("startedAtMs") or 0) - 60000 <= t <= (d.get("endedAtMs") or 0) + 60000: hit = cid
        if hit: owner[e] = hit; live_ids.add(hit)
        else: orphans.append(o)
    sessions = []
    for o in orphans:  # new session after an end notice or a 10-minute gap
        if not sessions or item_ms(o) - item_ms(sessions[-1][-1]) > 600000 or sessions[-1][-1].get("kind") == "end":
            sessions.append([])
        sessions[-1].append(o)
    # timelines for the date (voice-monitor per-call TSVs) count as "seen"
    for p in glob.glob(os.path.join(C.TIMELINE_DIR, "call-*.tsv")):
        cid = C.norm_id(os.path.basename(p)[:-4])
        if cid in files: live_ids.add(cid)
    # lean-out Part A, 2026-11-15, directed by Drayden: stop loading the retired Call Transcript.txt (was: recorded = C.recorded_ids())
    # recorded = C.recorded_ids()
    recorded = ledger_ids()
    logs, have_archive = archive_logs(date)
    not_in_tx = sorted(c for c in files if c not in recorded)
    out = [f"# Call gap report {date} (America/Phoenix)", "",
           f"Generated {datetime.datetime.now(C.PHX):%Y-%m-%d %I:%M %p} MST", "",
           f"## Call files for {date}: {len(files)}"]
    for cid, d in sorted(files.items(), key=lambda kv: kv[1].get("startedAtMs") or 0):
        out.append(f"- {cid} | {C.fmt(d.get('startedAtMs'), False)} to {C.fmt(d.get('endedAtMs'), False)} | ending={d.get('ending')} | turns={len(d.get('turns') or [])} | "
                   f"{'seen live' if cid in live_ids else 'not seen live'} | {'recorded' if cid in recorded else 'NOT recorded (ledger)'} | "
                   f"PC log: {pc_log_for(d, logs) or 'none matched in archive'}")
    out += ["", f"## (a) Seen live with no call file: {len(sessions)}"]
    for s in sessions:
        k = sum(1 for o in s if o["entry_id"] in kept)
        relays = [o for o in s if o.get("role") == "user"]
        first = relays[0]["text"] if relays else s[0].get("text", "")
        out.append(f"- live session {s[0]['time']} to {s[-1]['time']} | {len(s)} lines ({len(relays)} relays) | call id unknown (capture has none) | "
                   f"{'marked kept' if k else 'not yet marked kept (may still be in progress)'} | first: {' '.join(first.split())[:140]}")
    if not sessions: out.append("- none")
    out += ["", f"## (b) Call files not yet recorded in the ledger (Call Transcript.txt is retired): {len(not_in_tx)}"]
    out += ["(Legacy view. call_record.py stopped writing the ledger after 2026-11-12 (lean-out Part A, 2026-11-15, directed by Drayden); for later dates use section (c).)"]
    out += [f"- {c}" for c in not_in_tx] or ["- none"]
    # lean-out Part A, 2026-11-15, directed by Drayden: section (c), the primary completeness view, from the durable archive of PC logs
    no_final = sorted(n for n, r in logs.items() if r["kind"] != "final")
    no_sum = sorted(n for n, r in logs.items() if not r["_summary"])
    out += ["", f"## (c) PC spoken logs secured in the archive for {date}: {len(logs)} ({len(no_final)} partial only, {len(no_sum)} without a summary)"]
    if not have_archive: out.append("- archive MANIFEST.jsonl not found")
    for n, r in sorted(logs.items(), key=lambda kv: kv[1]["_st"]):
        out.append(f"- {n} | {r.get('call_start')} to {r.get('call_end')} | {r['kind']} | {r.get('bytes')} bytes | {'summary written' if r['_summary'] else 'NO summary yet'}")
    if have_archive and not logs: out.append("- none (no PC log secured for this date; if a call happened, run the end-of-call archive sync)")
    unmatched = sorted(c for c, d in files.items() if not pc_log_for(d, logs))
    out += ["", f"## (d) App call files with no matching PC log in the archive: {len(unmatched)}"]
    out += [f"- {c}" for c in unmatched] or ["- none"]
    os.makedirs(C.HANDOFF_DIR, exist_ok=True)
    rp = os.path.join(C.HANDOFF_DIR, f"gap-report-{date}.md")
    if os.path.exists(rp):
        import shutil; shutil.copy2(rp, rp + datetime.datetime.now().strftime(".backup-%Y%m%d-%H%M%S"))
    open(rp, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print(f"{date}: {len(files)} call file(s), {len(sessions)} live session(s) with no call file, {len(not_in_tx)} call file(s) not yet recorded in the ledger (legacy); "
          f"{len(logs)} PC log(s) in archive ({len(no_final)} partial only, {len(no_sum)} without summary), {len(unmatched)} app file(s) with no PC log. Report: {rp}")
    return rp

def main(argv):
    date = datetime.datetime.now(C.PHX).strftime("%Y-%m-%d")
    if "--date" in argv:
        try: date = argv[argv.index("--date") + 1]; datetime.date.fromisoformat(date)
        except Exception: print("bad --date; using today"); date = datetime.datetime.now(C.PHX).strftime("%Y-%m-%d")
    try: run(date)
    except Exception as e: print(f"gap check error: {type(e).__name__}: {e}")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
