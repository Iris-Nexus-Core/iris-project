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

