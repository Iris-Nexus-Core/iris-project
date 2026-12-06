#!/usr/bin/env python3
"""External monitor for Grok Bot voice-call capture (standard library only).

Read-only sources:
  1. Call files: <VOICE_DIR>/call-<uuid>.json (written by the voice service when a call ends).
  2. Live relays: the local search index (SQLite, opened read-only). Relayed voice requests
     appear there as role='user', in_main_chat=0 rows within seconds. The index does not carry
     the call ID, so live relays are grouped into a "live session" and tied to a call ID once
     the call file appears (by time window and by matching the file's nudges).

Usage:
  voice_monitor.py run                 run the poll loop in the foreground
  voice_monitor.py start               start in background with nohup (idempotent)
  voice_monitor.py stop                stop the background process
  voice_monitor.py status              show whether it is running
  voice_monitor.py note <call-id> <text...>   log a relay by hand
  voice_monitor.py timeline <call-id>  build timelines/<call-id>.tsv from an existing call file
  voice_monitor.py capture-status      summarize the live-capture files and state

Live capture (October 26, 2026): every CAPTURE_SEC seconds the run loop also copies each new
non-main-chat message in the search index (relayed call requests, end notices, the caller's last
words, and the agent's replies on those threads) to live-capture/*.jsonl, one fsynced JSON line
per item, so a call that crashes before its call file is written still leaves a record.
"""
import fcntl, glob, hashlib, json, os, re, signal, sqlite3, subprocess, sys, time

AGENT_ID = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"
VOICE_DIR = f"/home/box/agent-data/agents/{AGENT_ID}/voice-calls"
INDEX_DB = "/home/box/agent-data/search-index.db"
BASE = "/workspace/voice-monitor"
LOG = os.path.join(BASE, "monitor.log")
STATE_SLOTS = [os.path.join(BASE, "state-A.json"), os.path.join(BASE, "state-B.json")]
PIDFILE = os.path.join(BASE, "monitor.pid")
DAEMON_OUT = os.path.join(BASE, "daemon.out")
TIMELINE_DIR = os.path.join(BASE, "timelines")
TIMELINE_TEXT_CHARS = 80
POLL_SEC = 10
GRACE_SEC = 600            # 10 minutes after last activity with no call file -> FLAG
MATCH_SLACK_MS = 60_000    # an item may sit this far outside a file's start/end and still match
NORMAL_ENDINGS = {"hung-up"}
END_MARKER = "The call ended."
WRAPUP_MARKER = "What the user said on the call:"

os.environ.setdefault("TZ", "America/Phoenix")
time.tzset()

def ts(ms):
    return time.strftime("%Y-%m-%d %H:%M:%S MST", time.localtime(ms / 1000))

def now_ms():
    return int(time.time() * 1000)

def excerpt(text, n=150):
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[:n] + "..."

# ---------- durable log ----------
def log(kind, call_id, msg, backfill=False):
    line = f"{ts(now_ms())} | {kind}{' (backfill)' if backfill else ''} | {call_id} | {msg}\n"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())
    if sys.stdout.isatty():
        sys.stdout.write(line)
        sys.stdout.flush()

# ---------- crash-safe state (two-slot rotation) ----------
def _read_slot(path):
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        body = json.dumps(obj["data"], sort_keys=True)
        if hashlib.sha256(body.encode()).hexdigest() != obj["sha256"]:
            return None
        return obj
    except Exception:
        return None

def _load_slots(slots):
    found = [s for s in (_read_slot(p) for p in slots) if s]
    if not found:
        return None, 0
    best = max(found, key=lambda o: o["seq"])
    return best["data"], best["seq"]

def _save_slots(slots, data, seq):
    seq += 1
    body = json.dumps(data, sort_keys=True)
    obj = {"seq": seq, "written": ts(now_ms()), "sha256": hashlib.sha256(body.encode()).hexdigest(), "data": data}
    path = slots[seq % 2]                 # alternate slots; the other one stays intact
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(os.path.dirname(path))
    return seq

def _fsync_dir(d):
    dfd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)

def load_state():
    return _load_slots(STATE_SLOTS)

def save_state(data, seq):
    return _save_slots(STATE_SLOTS, data, seq)

def fresh_state():
    return {"files": {}, "items": {}, "backfilled": False}

# ---------- sources ----------
def read_call_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def index_rows(since_ms):
    """Read-only query of the local search index for non-main-chat user messages."""
    if not os.path.exists(INDEX_DB):
        return []
    con = sqlite3.connect(f"file:{INDEX_DB}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(
            "SELECT entry_id, timestamp_ms, body FROM messages "
            "WHERE agent_id=? AND role='user' AND in_main_chat=0 AND timestamp_ms>=? "
            "ORDER BY timestamp_ms, seq", (AGENT_ID, since_ms)).fetchall()
    finally:
        con.close()

def today_start_ms():
    lt = time.localtime()
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)) * 1000)

# ---------- relay / file matching ----------
LIVE = "call-id-pending (live; index has no call ID)"

def classify(body):
    if body.startswith(END_MARKER):
        return "end"
    if WRAPUP_MARKER in body:
        return "wrapup"
    return "relay"

def handle_entry(st, entry_id, t, body, backfill):
    kind = classify(body)
    st["items"][entry_id] = {"t": t, "kind": kind, "call": None, "flagged": False}
    if kind == "end":
        log("CALL-ENDED", LIVE, f"end-of-call notice relayed at {ts(t)}; expecting a call file", backfill)
    elif kind == "wrapup":
        log("WRAPUP", LIVE, f"caller's last words relayed at {ts(t)}: {excerpt(body)}", backfill)
    else:
        log("RELAY", LIVE, f"at {ts(t)}: {excerpt(body)}", backfill)

def match_file(st, d, backfill):
    cid, start, end = d.get("callId"), d.get("startedAtMs") or 0, d.get("endedAtMs") or 0
    got = {"relay": 0, "end": 0, "wrapup": 0}
    late = 0
    last_relay = None
    for it in st["items"].values():
        if it["call"] is None and start - MATCH_SLACK_MS <= it["t"] <= end + MATCH_SLACK_MS:
            it["call"] = cid
            got[it["kind"]] += 1
            late += 1 if it["flagged"] else 0
            if it["kind"] == "relay" and (last_relay is None or it["t"] > last_relay):
                last_relay = it["t"]
    n_nudges = len(d.get("nudges", []) or [])
    if sum(got.values()):
        extra = f"; {late} of these were FLAGGED earlier, so the file arrived late" if late else ""
        mism = f"; NOTE relays seen ({got['relay']}) != nudges in file ({n_nudges})" if got["relay"] != n_nudges else ""
        log("MATCH", cid, f"file accounts for {got['relay']} relays, {got['end']} end notice(s), {got['wrapup']} wrap-up(s) seen live{mism}{extra}", backfill)
    elif n_nudges:
        log("NOTE", cid, f"file has {n_nudges} nudges but none were seen live in the index", backfill)
    try:
        gmsg = relay_gap_msg(last_relay, d)
        if gmsg:
            log("RELAY-GAP", cid, gmsg, backfill)
    except Exception as e:
        log("WARN", cid, f"relay gap not computed ({type(e).__name__}: {e})", backfill)

def check_file(st, path, backfill):
    name = os.path.basename(path)
    mtime = os.path.getmtime(path)
    try:
        d = read_call_file(path)
    except Exception as e:
        log("FLAG", name, f"call file unreadable ({type(e).__name__}); will retry", backfill)
        return False
    turns, nudges = d.get("turns", []) or [], d.get("nudges", []) or []
    ending = d.get("ending")
    cid = d.get("callId", name[:-5])
    st_ms, en_ms = d.get("startedAtMs"), d.get("endedAtMs")
    log("CALL-FILE", cid, f"file mtime {ts(mtime*1000)}, startedAt {ts(st_ms) if st_ms else '?'}, endedAt {ts(en_ms) if en_ms else '?'}, ending={ending}, turns={len(turns)}, nudges={len(nudges)}", backfill)
    if ending not in NORMAL_ENDINGS:
        log("FLAG", cid, f"abnormal ending '{ending}'", backfill)
    if len(turns) == 0:
        log("FLAG", cid, "call file has zero turns", backfill)
    try:
        tpath, nrows = write_timeline(d, cid)
        log("TIMELINE", cid, f"per-turn timeline written to {tpath} ({nrows} rows)", backfill)
    except Exception as e:
        log("WARN", cid, f"timeline not written ({type(e).__name__}: {e})", backfill)
    match_file(st, d, backfill)
    st["files"][name] = mtime
    return True

# ---------- per-turn timeline ----------
def _whole_s(ms):
    """Whole seconds, truncated toward zero (one-second granularity, same as strftime)."""
    return int(ms / 1000)

def _as_ms(v):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None

def _tsv_cell(v):
    return " ".join(str(v).split())    # collapses tabs, newlines and runs of spaces

def build_timeline(d):
    """Return (rows, header) for a call dict. Turns plus nudges that carry an atMs time."""
    start = _as_ms(d.get("startedAtMs"))
    evs = []
    for i, t in enumerate(d.get("turns", []) or []):
        at = _as_ms(t.get("atMs"))
        if at is not None:
            evs.append((at, 0, i, t.get("speaker", "?"), t.get("id", ""), t.get("text", "")))
    for i, n in enumerate(d.get("nudges", []) or []):
        at = _as_ms(n.get("atMs"))
        if at is not None:
            evs.append((at, 1, i, "nudge", n.get("id", ""), n.get("request", n.get("text", ""))))
    evs.sort(key=lambda e: (e[0], e[1], e[2]))
    header = ["abs_time_phoenix", "offset_s", "gap_prev_s", "speaker", "id", "text_first_80"]
    rows, prev = [], None
    for at, _k, _i, spk, tid, text in evs:
        off = str(_whole_s(at - start)) if start is not None else ""
        gap = "" if prev is None else str(_whole_s(at - prev))
        rows.append([ts(at), off, gap, _tsv_cell(spk), _tsv_cell(tid), _tsv_cell(text)[:TIMELINE_TEXT_CHARS]])
        prev = at
    return rows, header

def write_timeline(d, cid):
    """Atomic save (temp file, fsync, rename) of timelines/<callId>.tsv. Returns (path, n_rows)."""
    os.makedirs(TIMELINE_DIR, exist_ok=True)
    rows, header = build_timeline(d)
    safe = os.path.basename(str(cid)) or "unknown"
    path = os.path.join(TIMELINE_DIR, f"{safe}.tsv")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\t".join(header) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(TIMELINE_DIR, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    return path, len(rows)

def relay_gap_msg(last_relay_ms, d):
    en = _as_ms(d.get("endedAtMs"))
    if last_relay_ms is None or en is None:
        return None
    return f"last live relay reached the index at {ts(last_relay_ms)}; call file endedAt {ts(en)}; gap {_whole_s(en - last_relay_ms)} s"

def check_grace(st, at_ms=None, backfill=False):
    """Cluster unmatched items (gaps < grace); flag clusters quiet for >= grace with no file."""
    n = at_ms if at_ms is not None else now_ms()
    pend = sorted((it for it in st["items"].values() if it["call"] is None and it["t"] <= n), key=lambda i: i["t"])
    clusters, cur = [], []
    for it in pend:
        if cur and it["t"] - cur[-1]["t"] >= GRACE_SEC * 1000:
            clusters.append(cur); cur = []
        cur.append(it)
    if cur:
        clusters.append(cur)
    for c in clusters:
        new = [i for i in c if not i["flagged"]]
        if not new or n - c[-1]["t"] < GRACE_SEC * 1000:
            continue
        for i in c:
            i["flagged"] = True
        relays = sum(1 for i in c if i["kind"] == "relay")
        ended = [i["t"] for i in c if i["kind"] == "end"]
        log("FLAG", "call-id-unknown", f"no call file {GRACE_SEC//60} min after last activity: {relays} relays from {ts(c[0]['t'])} to {ts(c[-1]['t'])}; last heard {ts(c[-1]['t'])}; end notice {'seen at ' + ts(ended[-1]) if ended else 'NOT seen'}", backfill)

def prune(st):
    cutoff = now_ms() - 2 * 86400 * 1000
    st["items"] = {k: v for k, v in st["items"].items() if v["t"] >= cutoff}

def poll(st, backfill=False):
    files = sorted(glob.glob(os.path.join(VOICE_DIR, "call-*.json")), key=os.path.getmtime)
    pending = []
    for p in files:
        name = os.path.basename(p)
        if name in st["files"]:
            continue
        try:
            d = read_call_file(p)
        except Exception:
            pending.append((int(os.path.getmtime(p) * 1000), p))
            continue
        if backfill and (d.get("startedAtMs") or 0) < today_start_ms():
            st["files"][name] = os.path.getmtime(p)   # older history: known, not logged
            continue
        pending.append(((d.get("endedAtMs") or int(os.path.getmtime(p) * 1000)) + MATCH_SLACK_MS, p))
    try:
        rows = index_rows(today_start_ms() if backfill else now_ms() - 86400 * 1000)
    except Exception as e:
        log("WARN", "-", f"search index not readable this poll ({type(e).__name__}: {e})")
        rows = []
    events = [(t, 0, (eid, body)) for eid, t, body in rows if eid not in st["items"]]
    # live: files are handled after new index rows; backfill: at endedAt + slack so trailing notices match
    events += [((k if backfill else now_ms()), 1, p) for k, p in pending]
    events.sort(key=lambda e: (e[0], e[1]))
    for t, kind, payload in events:
        if backfill:
            check_grace(st, at_ms=t, backfill=True)
        if kind == 0:
            handle_entry(st, payload[0], t, payload[1], backfill)
        else:
            check_file(st, payload, backfill)
    check_grace(st, backfill=backfill)

# ---------- live capture: flush-and-buffer (October 26, 2026) ----------
# Every CAPTURE_SEC seconds, copy each new non-main-chat message in the search index to disk as one
# JSON line, fsynced before the next one is read. Items go to live-capture/day-<YYYY-MM-DD>.jsonl
# (Phoenix date of the item), because the index carries no call ID or channel. When a call file
# appears, matching items get a "reconciled" marker line (the capture itself is never deleted).
# If no call file covers them within GRACE_SEC of the last activity, a "kept" marker line and a
# CAPTURE-KEPT log line say the capture is the surviving record.
CAPTURE_DIR = os.path.join(BASE, "live-capture")
CAPTURE_SLOTS = [os.path.join(CAPTURE_DIR, "capture-state-A.json"), os.path.join(CAPTURE_DIR, "capture-state-B.json")]
CAPTURE_SEC = 2.5
CAPTURE_SOURCE = "search-index.db messages (in_main_chat=0)"
CAPTURE_KEEP_MS = 2 * 86400 * 1000     # forget state for items / call files older than 2 days
END_NOTICE_BEFORE_MS = 5_000           # an end notice may be indexed this far before endedAt
END_NOTICE_AFTER_MS = MATCH_SLACK_MS   # ... and this far after it
STRICT_TAIL_MS = 5_000                 # relays/replies without a text or thread match: [start, end + 5 s]
SPEAKER = {
    "relay": "voice call -> agent (relayed request)",
    "end": "voice service (end-of-call notice)",
    "wrapup": "voice call -> agent (caller's last words, relayed at call end)",
    "reply": "agent -> voice call (reply on the relay's thread)",
}

def _norm(text):
    return " ".join(str(text).split())

def _h(text):
    return hashlib.sha256(_norm(text).encode()).hexdigest()[:16]

def thread_of(entry_id):
    m = re.match(r"(t\d+)", str(entry_id))
    return m.group(1) if m else str(entry_id)

def capture_rows(since_ms):
    """Read-only: every non-main-chat message (both roles) since since_ms."""
    if not os.path.exists(INDEX_DB):
        return []
    con = sqlite3.connect(f"file:{INDEX_DB}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(
            "SELECT entry_id, role, timestamp_ms, seq, body FROM messages "
            "WHERE agent_id=? AND in_main_chat=0 AND timestamp_ms>=? "
            "ORDER BY timestamp_ms, seq", (AGENT_ID, since_ms)).fetchall()
    finally:
        con.close()

def capture_file_for(t_ms, call_id=None):
    if call_id:
        return os.path.join(CAPTURE_DIR, f"{os.path.basename(str(call_id))}.jsonl")
    return os.path.join(CAPTURE_DIR, "day-" + time.strftime("%Y-%m-%d", time.localtime(t_ms / 1000)) + ".jsonl")

def append_jsonl(path, obj):
    """Append one JSON line and fsync it. If a crash left a torn last line, start on a fresh line."""
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        size = os.fstat(fd).st_size
        if size:
            with open(path, "rb") as r:
                r.seek(size - 1)
                if r.read(1) != b"\n":
                    line = b"\n" + line
        view = memoryview(line)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    finally:
        os.close(fd)
    if not size:
        _fsync_dir(os.path.dirname(path))   # make the new file's directory entry durable too

def read_jsonl(path):
    """Yield parsed lines; a torn or corrupt line is skipped, never fatal."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    yield json.loads(raw)
                except ValueError:
                    continue
    except OSError:
        return

def captured_entry_ids():
    """Entry IDs already on disk. The capture files are the source of truth, so an item written just
    before a crash (but after the last state save) is never written twice."""
    seen = set()
    for p in glob.glob(os.path.join(CAPTURE_DIR, "*.jsonl")):
        for o in read_jsonl(p):
            if o.get("type") == "item" and o.get("entry_id"):
                seen.add(o["entry_id"])
    return seen

def fresh_capture_state():
    return {"items": {}, "calls": {}, "files": {}, "since_ms": None}

def capture_open(at_ms=None):
    """Load capture state (two-slot rotation) and the on-disk entry IDs. Never raises."""
    cap = {"st": fresh_capture_state(), "seq": 0, "seen": set(), "last_err": None, "ok": False}
    try:
        os.makedirs(CAPTURE_DIR, exist_ok=True)
        st, seq = _load_slots(CAPTURE_SLOTS)
        if st is None:
            st = fresh_capture_state()
            st["since_ms"] = today_start_ms()  # first run: capture everything from today
        cap.update(st=st, seq=seq, seen=captured_entry_ids(), ok=True)
        log("CAPTURE-START", "-", f"live capture every {CAPTURE_SEC}s to {CAPTURE_DIR} ({len(cap['seen'])} items already on disk, state_seq={seq})")
    except Exception as e:
        log("WARN", "-", f"live capture could not start ({type(e).__name__}: {e})")
    return cap

def capture_tick_safe(cap, at_ms=None):
    """One capture pass; errors are logged once per distinct message so a 2.5 s loop cannot flood the log."""
    if not cap.get("ok"):
        return
    try:
        if capture_tick(cap, at_ms):
            cap["seq"] = _save_slots(CAPTURE_SLOTS, cap["st"], cap["seq"])
        if cap["last_err"]:
            log("CAPTURE-OK", "-", "live capture recovered")
        cap["last_err"] = None
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        if msg != cap["last_err"]:
            log("WARN", "-", f"live capture error ({msg}); will retry every {CAPTURE_SEC}s")
        cap["last_err"] = msg

def capture_tick(cap, at_ms=None):
    """Ingest new index rows, register new call files, reconcile, then apply the keep rule.
    Returns True when the state changed and should be saved."""
    n = at_ms if at_ms is not None else now_ms()
    st = cap["st"]
    changed = False
    since = st.get("since_ms") or (n - 86400 * 1000)
    for eid, role, t, seq, body in capture_rows(since):
        if eid in st["items"] or eid in cap["seen"]:
            if eid not in st["items"]:          # on disk but state lost: rebuild the state entry, do not rewrite
                st["items"][eid] = _cap_item(eid, role, t, body)
                changed = True
            continue
        it = _cap_item(eid, role, t, body)
        path = capture_file_for(t)
        append_jsonl(path, {
            "type": "item",
            "time": ts(t),
            "captured_at": ts(n),
            "source": CAPTURE_SOURCE,
            "speaker": SPEAKER[it["kind"]],
            "role": role,
            "kind": it["kind"],
            "thread": it["thread"],
            "entry_id": eid,
            "seq": seq,
            "call_id": None,
            "call_id_status": "pending (the search index has no call ID or channel)",
            "text": body,
        })
        cap["seen"].add(eid)
        st["items"][eid] = it
        changed = True
    if st.get("since_ms") is not None:
        st["since_ms"] = None                   # after the first pass, look back 24 h like the monitor
        changed = True
    changed |= _cap_register_files(st, n)
    changed |= _cap_reconcile(st, n)
    changed |= _cap_keep(st, n)
    changed |= _cap_prune(st, n)
    return changed

def _cap_item(eid, role, t, body):
    kind = "reply" if role == "assistant" else classify(body)
    return {"t": t, "kind": kind, "thread": thread_of(eid), "h": _h(body) if kind == "relay" else None,
            "file": os.path.basename(capture_file_for(t)), "call": None, "kept": False}

def _cap_register_files(st, n):
    changed = False
    try:
        names = os.listdir(VOICE_DIR)
    except OSError:
        return False
    for name in names:
        if not (name.startswith("call-") and name.endswith(".json")) or name in st["files"]:
            continue
        path = os.path.join(VOICE_DIR, name)
        try:
            mtime = os.path.getmtime(path)
            if mtime * 1000 < n - CAPTURE_KEEP_MS:
                st["files"][name] = mtime       # old history: known, not needed for matching
                changed = True
                continue
            d = read_call_file(path)
        except Exception:
            continue                            # being written or unreadable: retry next tick
        cid = d.get("callId", name[:-5])
        st["calls"][cid] = {"start": _as_ms(d.get("startedAtMs")) or 0,
                            "end": _as_ms(d.get("endedAtMs")) or int(mtime * 1000),
                            "nudges": [_h(x.get("request", x.get("text", ""))) for x in (d.get("nudges") or [])],
                            "path": path}
        st["files"][name] = mtime
        changed = True
    return changed

def _cap_match(st, it):
    calls = st["calls"]
    t = it["t"]
    if it["kind"] == "relay":
        for cid, c in calls.items():
            if it["h"] and it["h"] in c["nudges"]:
                return cid                      # exact: relay text equals a nudge request in the call file
    if it["kind"] == "reply":
        parent = st["items"].get(it["thread"] + "u")
        if parent is not None:
            return parent["call"]               # follows its relay (None = wait)
    if it["kind"] == "end":
        best = [(abs(t - c["end"]), cid) for cid, c in calls.items()
                if c["end"] - END_NOTICE_BEFORE_MS <= t <= c["end"] + END_NOTICE_AFTER_MS]
        return min(best)[1] if best else None
    if it["kind"] == "wrapup":
        best = [(abs(t - c["end"]), cid) for cid, c in calls.items()
                if c["end"] - END_NOTICE_BEFORE_MS <= t <= c["end"] + END_NOTICE_AFTER_MS]
        return min(best)[1] if best else None
    for cid, c in calls.items():
        if c["start"] <= t <= c["end"] + STRICT_TAIL_MS:
            return cid
    return None

def _cap_reconcile(st, n):
    newly = {}
    progress = True
    while progress:                             # replies wait for their relay, so repeat until stable
        progress = False
        for eid, it in sorted(st["items"].items(), key=lambda kv: kv[1]["t"]):
            if it["call"]:
                continue
            cid = _cap_match(st, it)
            if cid:
                it["call"] = cid
                newly.setdefault((cid, it["file"]), []).append(eid)
                progress = True
    for (cid, fname), eids in sorted(newly.items()):
        late = [e for e in eids if st["items"][e]["kept"]]
        path = os.path.join(CAPTURE_DIR, fname)
        append_jsonl(path, {"type": "reconciled", "time": ts(n), "call_id": cid,
                            "call_file": st["calls"][cid]["path"], "entry_ids": eids,
                            "previously_kept": late,
                            "note": "call file exists; this capture is kept alongside it"})
        log("CAPTURE-RECONCILED", cid, f"{len(eids)} captured item(s) in {path} matched the call file"
            + (f"; {len(late)} had been kept as the surviving record, so the file arrived late" if late else "")
            + "; capture kept")
    return bool(newly)

def _cap_keep(st, n):
    pend = sorted((it for it in st["items"].values() if not it["call"] and it["t"] <= n), key=lambda i: i["t"])
    clusters, cur = [], []
    for it in pend:
        if cur and it["t"] - cur[-1]["t"] >= GRACE_SEC * 1000:
            clusters.append(cur); cur = []
        cur.append(it)
    if cur:
        clusters.append(cur)
    changed = False
    by_ref = {id(v): k for k, v in st["items"].items()}
    for c in clusters:
        if not [i for i in c if not i["kept"]] or n - c[-1]["t"] < GRACE_SEC * 1000:
            continue
        new = [i for i in c if not i["kept"]]
        for i in new:
            i["kept"] = True
        files = sorted({i["file"] for i in new})
        for fname in files:
            eids = [by_ref[id(i)] for i in new if i["file"] == fname]
            append_jsonl(os.path.join(CAPTURE_DIR, fname), {
                "type": "kept", "time": ts(n), "call_id": None, "entry_ids": eids,
                "first": ts(c[0]["t"]), "last": ts(c[-1]["t"]),
                "note": f"no call file {GRACE_SEC // 60} min after last activity; this capture is the surviving record"})
        kinds = {k: sum(1 for i in new if i["kind"] == k) for k in ("relay", "reply", "end", "wrapup")}
        log("CAPTURE-KEPT", "call-id-unknown",
            f"no call file {GRACE_SEC // 60} min after last activity; capture kept as the surviving record: "
            f"{kinds['relay']} relays, {kinds['reply']} replies, {kinds['end']} end notices, {kinds['wrapup']} wrap-ups "
            f"from {ts(c[0]['t'])} to {ts(c[-1]['t'])} in " + ", ".join(os.path.join(CAPTURE_DIR, f) for f in files))
        changed = True
    return changed

def _cap_prune(st, n):
    cutoff = n - CAPTURE_KEEP_MS
    before = (len(st["items"]), len(st["calls"]))
    st["items"] = {k: v for k, v in st["items"].items() if v["t"] >= cutoff}
    st["calls"] = {k: v for k, v in st["calls"].items() if v["end"] >= cutoff}
    return before != (len(st["items"]), len(st["calls"]))

def capture_status_cmd():
    st, seq = _load_slots(CAPTURE_SLOTS)
    print(f"capture dir: {CAPTURE_DIR}  state_seq={seq}")
    for p in sorted(glob.glob(os.path.join(CAPTURE_DIR, "*.jsonl"))):
        lines = list(read_jsonl(p))
        items = [o for o in lines if o.get("type") == "item"]
        rec = sum(len(o.get("entry_ids", [])) for o in lines if o.get("type") == "reconciled")
        kept = sum(len(o.get("entry_ids", [])) for o in lines if o.get("type") == "kept")
        roles = {r: sum(1 for o in items if o.get("role") == r) for r in ("user", "assistant")}
        span = f"{items[0]['time']} to {items[-1]['time']}" if items else "-"
        print(f"{os.path.basename(p)}: {len(items)} items ({roles['user']} from the call, {roles['assistant']} agent replies), "
              f"{rec} reconciled, {kept} kept; {span}")
    if st:
        pend = [k for k, v in st["items"].items() if not v["call"]]
        print(f"state: {len(st['items'])} items, {len(pend)} not yet matched to a call file, {len(st['calls'])} recent call files")
    return 0

# ---------- process control ----------
def running_pid():
    try:
        pid = int(open(PIDFILE).read().strip())
        os.kill(pid, 0)
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"voice_monitor.py" in f.read():
                return pid
    except Exception:
        pass
    return None

def run():
    os.makedirs(BASE, exist_ok=True)
    lockf = open(PIDFILE + ".lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another instance holds the lock; exiting")
        return 1
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__("flag", True))
    signal.signal(signal.SIGINT, lambda *a: stop.__setitem__("flag", True))
    st, seq = load_state()
    if st is None:
        st = fresh_state()
    log("START", "-", f"monitor started pid={os.getpid()} poll={POLL_SEC}s capture={CAPTURE_SEC}s grace={GRACE_SEC//60}min state_seq={seq}")
    if not st["backfilled"]:
        poll(st, backfill=True)
        st["backfilled"] = True
        log("BACKFILL-DONE", "-", f"backfill complete: {len(st['items'])} index items today, {len(st['files'])} call files known")
        seq = save_state(st, seq)
    cap = capture_open()
    tick = 0                               # one tick = 0.5 s
    capture_every = max(1, int(CAPTURE_SEC * 2))
    poll_every = POLL_SEC * 2
    while not stop["flag"]:
        if tick % capture_every == 0:      # live capture first, so new items are on disk before files are matched
            capture_tick_safe(cap)
        if tick % poll_every == 0:
            try:
                poll(st)
                prune(st)
                seq = save_state(st, seq)
            except Exception as e:
                log("WARN", "-", f"poll error {type(e).__name__}: {e}")
        tick += 1
        time.sleep(0.5)
    capture_tick_safe(cap)                 # final flush on a clean stop
    log("STOP", "-", f"monitor stopping pid={os.getpid()}")
    try:
        os.remove(PIDFILE)
    except OSError:
        pass
    return 0

def start():
    pid = running_pid()
    if pid:
        print(f"already running (pid {pid})")
        return 0
    os.makedirs(BASE, exist_ok=True)
    out = open(DAEMON_OUT, "a")
    p = subprocess.Popen(["nohup", sys.executable, os.path.abspath(__file__), "run"],
                         stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, cwd=BASE)
    time.sleep(1.5)
    print(f"started (pid {running_pid() or p.pid})")
    return 0

def stop_cmd():
    pid = running_pid()
    if not pid:
        print("not running")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(30):
        if not running_pid():
            print(f"stopped (pid {pid})")
            return 0
        time.sleep(0.5)
    print(f"pid {pid} did not stop within 15s")
    return 1

def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "run":
        return run()
    if cmd == "start":
        return start()
    if cmd == "stop":
        return stop_cmd()
    if cmd == "status":
        pid = running_pid()
        print(f"running (pid {pid})" if pid else "not running")
        return 0
    if cmd == "note" and len(argv) >= 4:
        log("NOTE", argv[2], f"manual relay note at {ts(now_ms())}: {excerpt(' '.join(argv[3:]))}")
        return 0
    if cmd == "timeline" and len(argv) == 3:
        return timeline_cmd(argv[2])
    if cmd == "capture-status":
        return capture_status_cmd()
    print(__doc__)
    return 2

def timeline_cmd(call_id):
    """On-demand timeline for an existing call file. Reads only; does not touch monitor state."""
    cid = call_id[:-5] if call_id.endswith(".json") else call_id
    cid = os.path.basename(cid)
    if not cid.startswith("call-"):
        cid = "call-" + cid
    path = os.path.join(VOICE_DIR, cid + ".json")
    if not os.path.exists(path):
        print(f"no call file at {path}")
        return 1
    d = read_call_file(path)
    real_cid = d.get("callId", cid)
    tpath, nrows = write_timeline(d, real_cid)
    log("TIMELINE", real_cid, f"per-turn timeline written to {tpath} ({nrows} rows; on demand)")
    print(f"wrote {tpath} ({nrows} rows)")
    try:
        start, end = _as_ms(d.get("startedAtMs")) or 0, _as_ms(d.get("endedAtMs")) or 0
        rel = [t for _e, t, b in index_rows(start - MATCH_SLACK_MS)
               if t <= end + MATCH_SLACK_MS and classify(b) == "relay"]
        gmsg = relay_gap_msg(max(rel) if rel else None, d)
        print(gmsg or "no live relays found in the index for this call window")
    except Exception as e:
        print(f"relay gap not computed ({type(e).__name__}: {e})")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
