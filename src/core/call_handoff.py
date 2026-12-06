#!/usr/bin/env python3
"""Usage: call_handoff.py <call id>  (with or without 'call-' prefix)
Writes handoff/last_call_handoff.md and handoff/handoff-<callid>.md; prints one summary line."""
import collections, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import call_common as C

STOP = set("""a an the and or but so to of in on at for with from by about is are was were be been am i
you he she it we they me my your his her our their this that these those what which who how why when where
do does did can could would should will just like um uh okay ok yeah yes no not hey hi hello please thanks
thank go going gonna get got want wanna know think let lets let's me there here then than also really
right now one some any all if as up out back call iris grok bot again more see say said tell its it's i'm
that's don't im dont have has had need make kind sort thing things something well oh sure maybe actually give cause because said saying sorry repeat talk soon good great mean pretty much way look little lot even still into over them him only very much""".split())

def topics(texts, n=6):
    words = []
    for t in texts:
        for w in re.findall(r"[A-Za-z][A-Za-z$'\-]{2,}", t):
            lw = w.lower().strip("'-")
            if "'" in lw: continue
            if lw not in STOP and len(lw) > 2: words.append(lw)
    c = collections.Counter(words)
    return [w for w, _ in c.most_common(n)]

def is_user(sp): return str(sp).lower() in ("user", "human", "caller")

def from_file(d):
    turns = d.get("turns") or []
    rows = [(t.get("atMs", 0), "USER" if is_user(t.get("speaker")) else "GROK BOT", t.get("text", "")) for t in turns]
    user = [r[2] for r in rows if r[0] is not None and r[1] == "USER"]
    nudges = d.get("nudges") or []
    last_req = nudges[-1].get("request") if nudges else None
    if not last_req and user: last_req = user[-1]
    return rows, user, last_req, d.get("startedAtMs"), d.get("endedAtMs"), d.get("ending") or "?"

def from_capture(cid):
    lines = C.capture_lines()
    eids = set()
    for o in lines:
        if o.get("type") == "reconciled" and C.norm_id(str(o.get("call_id") or "")) == cid:
            eids |= set(o.get("entry_ids") or [])
    items = [o for o in lines if o.get("type") == "item" and (o.get("entry_id") in eids or
             C.norm_id(str(o.get("call_id") or "")) == cid or cid[:8] in str(o.get("text", "")))]
    return items

# --- lean-out Part A, 2026-11-15, directed by Drayden ---
# CUT (stop running, never delete): the handoff file is replaced by the per-call
# structured summary in ai-memory/transcripts/summaries/SUMMARIES.md, written by
# archive_call.py summary after the raw log is secured (Next-phase Part C;
# Iris_Systems_Inventory_2026-11-13.md section 2 and section 10). Existing files in
# handoff/ are kept as history. The original code below is intact; pass --legacy
# (or set CALL_HANDOFF_LEGACY=1) to run it on purpose.
RETIRED = True

def main(argv):
    legacy = "--legacy" in argv or os.environ.get("CALL_HANDOFF_LEGACY") == "1"
    argv = [a for a in argv if a != "--legacy"]
    if RETIRED and not legacy:
        print("call_handoff.py is retired from the end-of-call path (lean-out Part A, 2026-11-15, directed by Drayden). "
              "Nothing written. The per-call summary is archive_call.py summary -> transcripts/summaries/SUMMARIES.md. "
              "To build a legacy handoff anyway: call_handoff.py --legacy <call id>")
        return 0
    # --- end lean-out Part A, 2026-11-15, directed by Drayden ---
    if len(argv) < 2:
        print("usage: call_handoff.py <call id>"); return 2
    cid = C.norm_id(argv[1])
    d = C.load_call(cid)
    note = ""
    if d is not None:
        rows, user, last_req, st, en, ending = from_file(d)
        source = f"call file {C.call_path(cid)}"
    else:
        items = from_capture(cid)
        note = "CALL FILE MISSING: built from live-capture lines" if items else "CALL FILE MISSING and no live-capture lines found for this call"
        source = note
        import datetime as _dt
        def ms(o):
            try: return int(_dt.datetime.strptime(o["time"].replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=C.PHX).timestamp() * 1000)
            except Exception: return 0
        rows = [(ms(o), "USER (relay)" if o.get("role") == "user" else "GROK BOT", o.get("text", "")) for o in items]
        user = [r[2] for r in rows if r[1].startswith("USER")]
        relays = [o for o in items if o.get("kind") in ("relay", "wrapup")]
        last_req = relays[-1]["text"] if relays else None
        st = rows[0][0] if rows else None; en = rows[-1][0] if rows else None
        ending = "unknown (no call file)"
    last6 = list(reversed(rows[-6:]))
    md = [f"# Call handoff: {cid}", "", f"- Call id: {cid}", f"- Source: {source}",
          f"- Started: {C.fmt(st)}", f"- Ended: {C.fmt(en)}", f"- How it ended: {ending}", ""]
    if note: md += [f"> {note}", ""]
    md += ["## Last 6 turns (newest first, verbatim)", ""]
    md += [f"{i}. [{C.fmt(t, False)}] {sp}: {tx}" for i, (t, sp, tx) in enumerate(last6, 1)] or ["(none)"]
    md += ["", f"**Caller's last request:** {last_req or '(none found)'}", ""]
    os.makedirs(C.HANDOFF_DIR, exist_ok=True)
    text = "\n".join(md)
    for name in ("last_call_handoff.md", f"handoff-{cid}.md"):
        p = os.path.join(C.HANDOFF_DIR, name)
        if os.path.exists(p):
            import shutil, time
            shutil.copy2(p, p + time.strftime(".backup-%Y%m%d-%H%M%S"))
        with open(p, "w", encoding="utf-8") as f: f.write(text)
    when = C.fmt(st).replace(":00 ", " ") if st else "unknown time"
    if st:
        import datetime
        when = datetime.datetime.fromtimestamp(st / 1000, C.PHX).strftime("%Y-%m-%d %I:%M %p MST")
    tp = topics(user + ([last_req] if last_req else []))
    lr = " ".join((last_req or "none").split())
    line = f"Last call {when}: call {cid[:8]} ({ending}) covered {', '.join(tp) if tp else 'no clear topics'}"
    if note: line += "; call file missing, built from live capture"
    room = min(160, 399 - len(line) - len("; last request: ."))
    if room > 20:
        line += f"; last request: {lr[:room].rstrip()}{'...' if len(lr) > room else ''}."
    else: line += "."
    print(line[:399])
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
