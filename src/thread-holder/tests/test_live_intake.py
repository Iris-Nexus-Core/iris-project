#!/usr/bin/env python3
"""Live intake tests (Dec 5, 2026). Everything runs in a temp sandbox (TH_HOME, TH_CAPTURE, TH_TEST_MW_DIR): copies of
the warm thread inputs, the capture files and the weighted map. Real files are read-only here; the chain is only read.
Run: python3 tests/test_live_intake.py"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REAL_CAP = Path("/workspace/voice-monitor/live-capture")
MEM = Path("/workspace/iris/ai-memory")
TODAY = f"day-{datetime.now().strftime('%Y-%m-%d')}.jsonl"
RESULTS = []


def sandbox(keep_today: int = 150) -> dict:
    t = Path(tempfile.mkdtemp(prefix="th-live-test-"))
    (t / "th" / "state").mkdir(parents=True)
    (t / "cap").mkdir()
    (t / "mw").mkdir()
    for f in REAL_CAP.glob("day-*.jsonl"):
        if f.name == TODAY:
            lines = f.read_text(encoding="utf-8").splitlines(keepends=True)[:keep_today]
            (t / "cap" / f.name).write_text("".join(lines), encoding="utf-8")
        else:
            shutil.copy2(f, t / "cap" / f.name)
    shutil.copy2(MEM / "memory_weights.json", t / "mw" / "memory_weights.json")
    shutil.copy2(MEM / "hot" / "memory_focus.md", t / "mw" / "memory_focus.md")
    real_state = json.loads((HERE / "state" / "flush.json").read_text())
    real_state.pop("intake", None)
    real_state["wb_counted"] = real_state.get("wb_counted", [])
    real_state["weighted_backup"] = "sandbox"
    (t / "th" / "state" / "flush.json").write_text(json.dumps(real_state))
    env = {**os.environ, "TH_HOME": str(t / "th"), "TH_CAPTURE": str(t / "cap"), "TH_TEST_MW_DIR": str(t / "mw"),
           "TH_NO_SELF_REVIEW": "1", "TZ": "America/Phoenix"}
    env.pop("TH_TEST_CRASH_AFTER_APPEND", None)
    # base warm thread = full rebuild from the truncated capture (what the old demon would have held)
    py(env, "import warm_thread as WT, json; p=json.loads(C.CHAIN.read_text()); WT.build(p, {}); out({'ok':1})")
    return {"dir": t, "env": env}


PRE = ("import sys, json, os; sys.path.insert(0, %r); import common as C\n"
       "def out(o): print('@@'+json.dumps(o, default=str))\n") % str(HERE)


def py(env, code, expect_rc=0):
    p = subprocess.run([sys.executable, "-c", PRE + code], env=env, capture_output=True, text=True, cwd=str(HERE),
                       timeout=120)
    if p.returncode != expect_rc:
        raise AssertionError(f"rc {p.returncode}: {p.stderr[-2000:]}")
    for line in p.stdout.splitlines():
        if line.startswith("@@"):
            return json.loads(line[2:])
    return None


def cap_item(entry_id, text, kind="relay", t=None, seq=None):
    role = "assistant" if kind == "reply" else "user"
    return {"type": "item", "time": t or datetime.now().strftime("%Y-%m-%d %H:%M:%S MST"),
            "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S MST"), "source": "TEST",
            "speaker": "TEST", "role": role, "kind": kind, "thread": "tTEST", "entry_id": entry_id,
            "seq": seq or 0, "call_id": None, "text": text}


def append_cap(sb, rows, raw_tail: str = ""):
    with open(sb["dir"] / "cap" / TODAY, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        f.write(raw_tail)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


POLL = ("import intake as IN, time\nIN.HOLDBACK_S = %s\ni = IN.Intake()\nlanded = i.poll(force=%s)\n")


def t_incremental_equals_rebuild():
    sb = sandbox(keep_today=120)
    env = sb["env"]
    full = (REAL_CAP / TODAY).read_text(encoding="utf-8").splitlines(keepends=True)
    append_cap(sb, [])
    with open(sb["dir"] / "cap" / TODAY, "a", encoding="utf-8") as f:
        f.write("".join(full[120:]))
    r = py(env, POLL % (0, True) + "out({'landed': len(landed), 'keys': [x['key'] for x in landed]})")
    cmp = py(env, "import warm_thread as WT\nreb={x['key']:x for x in WT.rebuild_lines()[0]}\nlive=WT.read_live()\n"
             "new=[x for x in live if x.get('landed')=='live']\n"
             "sha=sum(1 for x in new if reb.get(x['key'],{}).get('text_sha')==x['text_sha'])\n"
             "w=sum(1 for x in new if (reb.get(x['key'],{}).get('weight') or {}).get('weight')==x['weight']['weight'] and (reb.get(x['key'],{}).get('weight') or {}).get('kinds')==x['weight']['kinds'])\n"
             "missing=[k for k in reb if k not in {x['key'] for x in live}]\n"
             "dup=len(live)-len({x['key'] for x in live})\n"
             "out({'new':len(new),'sha_eq':sha,'w_eq':w,'missing':missing,'dup':dup})")
    check("incremental: real capture rows land live", r["landed"] > 0 and r["landed"] == cmp["new"], f"{r['landed']} landed")
    check("incremental == rebuild: text_sha", cmp["sha_eq"] == cmp["new"], f"{cmp['sha_eq']}/{cmp['new']}")
    check("incremental == rebuild: landing weight+kinds", cmp["w_eq"] == cmp["new"], f"{cmp['w_eq']}/{cmp['new']}")
    check("incremental == rebuild: no missing call keys, no dups",
          not [k for k in cmp["missing"] if k.startswith("call:")] and cmp["dup"] == 0,
          f"missing call {len([k for k in cmp['missing'] if k.startswith('call:')])}, dup {cmp['dup']}")
    return sb


def t_crash_replay():
    sb = sandbox()
    env = sb["env"]
    before = py(env, "out({'size': C.WARM.stat().st_size, 'n': len(C.WARM.read_text().splitlines())})")
    append_cap(sb, [cap_item(f"tCRASH{i}u", f"[TEST LINE {i}] crash replay probe") for i in range(5)])
    py({**env, "TH_TEST_CRASH_AFTER_APPEND": "intake"}, POLL % (0, True), expect_rc=9)
    mid = py(env, "out({'size': C.WARM.stat().st_size, 'unfinished': [e['seq'] for e in C.wal_unfinished(('intake',))]})")
    check("crash: append happened, WAL intake left unfinished", mid["size"] > before["size"] and mid["unfinished"],
          f"+{mid['size'] - before['size']} bytes, unfinished {mid['unfinished']}")
    rec = py(env, "import intake as IN\nr=IN.recover_wal()\nout({'rec': r, 'size': C.WARM.stat().st_size})")
    check("crash: recovery truncates back exactly", rec["size"] == before["size"], f"{rec['rec']}")
    r = py(env, POLL % (0, True) + "import warm_thread as WT\nlive=WT.read_live()\n"
           "out({'landed': len(landed), 'dup': len(live)-len({x['key'] for x in live}), "
           "'crash_lines': sum(1 for x in live if x['key'].startswith('call:tCRASH'))})")
    check("crash: rows re-land once from the unmoved cursor", r["landed"] == 5 and r["crash_lines"] == 5 and r["dup"] == 0, str(r))
    r2 = py(env, POLL % (0, True) + "out({'landed': len(landed)})")
    check("replay idempotent: second poll lands nothing", r2["landed"] == 0)
    # crash after done but before cursor commit: keys dedupe
    py(env, "C.write_json(C.INTAKE_CURSOR, {'capture': {'file': %r, 'offset': 0}, 'tap': {'offset': 0}})" % TODAY)
    r3 = py(env, POLL % (0, True) + "out({'landed': len(landed), 'dup': i.stats['dup']})")
    check("cursor rewound to 0: keys dedupe everything", r3["landed"] == 0 and r3["dup"] > 0, str(r3))
    return sb


def t_bumps_and_cap():
    sb = sandbox()
    env = sb["env"]
    base = py(env, "import weighted_bridge as WB\nMW=WB._mw()\nd=MW.load()\n"
              "out({e['id']:(e.get('demon') or {}).get('bump',0) for e in d['entries']})")
    append_cap(sb, [cap_item("tBUMP1u", "[TEST LINE] I decided: the covenant stays as written, go ahead")])
    code = POLL % (0, True) + ("import weighted_bridge as WB, json\nst=C.load_state()\nres=WB.bookkeep_lines(landed, st)\n"
                               "C.flush_state(st)\nMW=WB._mw()\nd=MW.load()\n"
                               "out({'trig': (res or {}).get('trigger'), 'bump': {e['id']:(e.get('demon') or {}).get('bump',0) for e in d['entries']},"
                               "'keys': {e['id']:(e.get('demon') or {}).get('counted_keys',[]) for e in d['entries']}})")
    r1 = py(env, code)
    gained = round(r1["bump"]["covenant"] - base["covenant"], 4)
    exp = round(min(0.005 * 3, 0.05 - base["covenant"]), 4)
    check("bump: one covenant hit lands per line, 0.005 x weight (or to the cap)", gained == exp,
          f"base {base['covenant']} +{gained} (expected +{exp})")
    # replay: state's wb_counted wiped (crash before state flush) -> keys in the map file still stop a double bump
    r2 = py(env, "import weighted_bridge as WB\nst=C.load_state()\nst['wb_counted']=[]\nWB.bookkeep(None, st)\n"
            "import warm_thread as WT\nres=WB.bookkeep(None, st)\nMW=WB._mw()\nd=MW.load()\n"
            "out({e['id']:(e.get('demon') or {}).get('bump',0) for e in d['entries']})")
    check("bump idempotent across replay (keys saved with the bump)", r2["covenant"] == r1["bump"]["covenant"],
          f"{r1['bump']['covenant']} -> {r2['covenant']}")
    # cap: 25 distinct high-weight covenant lines
    append_cap(sb, [cap_item(f"tCAP{i}u", f"[TEST LINE {i}] I decided the covenant point {i} holds, go ahead") for i in range(25)])
    r3 = py(env, code)
    check("cap: demon bump never exceeds 0.05", r3["bump"]["covenant"] <= 0.05 + 1e-9 and r3["bump"]["covenant"] == 0.05,
          f"bump {r3['bump']['covenant']}")
    return sb


def t_ordering_holdback_late_torn_quarantine():
    sb = sandbox()
    env = sb["env"]
    now = datetime.now()
    t2 = now.strftime("%Y-%m-%d %H:%M:%S MST")
    t1 = datetime.fromtimestamp(now.timestamp() - 5).strftime("%Y-%m-%d %H:%M:%S MST")
    t0 = datetime.fromtimestamp(now.timestamp() - 60).strftime("%Y-%m-%d %H:%M:%S MST")
    # B (later time) written before A (earlier time) in the file: holdback sorts them
    append_cap(sb, [cap_item("tORDB", "[TEST LINE] B second", "reply", t2, 2), cap_item("tORDA", "[TEST LINE] A first", "relay", t1, 1)])
    r = py(env, "import intake as IN, time\ni=IN.Intake()\na=i.poll()\ntime.sleep(1.7)\nb=i.poll()\n"
           "out({'first_tick': len(a), 'second': [x['key'] for x in b]})")
    check("holdback: nothing lands in the first 1.5 s", r["first_tick"] == 0, str(r))
    check("ordering: held rows land sorted by time", r["second"] == ["call:tORDA", "call:tORDB"], str(r["second"]))
    append_cap(sb, [cap_item("tLATE", "[TEST LINE] late arrival", "relay", t0, 3)])
    r = py(env, POLL % (0, True) + "out([(x['key'], x.get('late')) for x in landed])")
    check("late: an earlier-timed row after later rows lands at the end tagged late", r == [["call:tLATE", True]], str(r))
    # torn line, then bad json, then NUL text, then good
    append_cap(sb, [], raw_tail='{"type": "item", "time": "' + t2 + '", "kind": "relay", "entry_id": "tTORN", "te')
    r = py(env, POLL % (0, True) + "out({'landed': len(landed)})")
    check("torn last line waits (not consumed, not quarantined)", r["landed"] == 0 and not (sb["dir"] / "th/state/quarantine.jsonl").exists())
    with open(sb["dir"] / "cap" / TODAY, "a") as f:
        f.write('xt": "[TEST LINE] torn then completed", "role": "user", "speaker": "T", "seq": 9}\n')
        f.write("{not json\n")
        f.write(json.dumps(cap_item("tNUL", "bad\u0000text")) + "\n")
        f.write(json.dumps(cap_item("tGOOD", "[TEST LINE] good after bad rows")) + "\n")
    r = py(env, POLL % (0, True) + "out([x['key'] for x in landed])")
    q = (sb["dir"] / "th/state/quarantine.jsonl").read_text().splitlines()
    check("torn line lands once completed; bad rows quarantined; tail not blocked",
          r == ["call:tTORN", "call:tGOOD"] and len(q) == 2, f"landed {r}, quarantined {len(q)}")
    return sb


def t_tap_alias_reconcile():
    sb = sandbox()
    env = sb["env"]
    msg = "[TEST LINE] tap and capture carry the same relayed words"
    out = subprocess.run([sys.executable, str(HERE / "tap.py"), "add", "--call", "voice:call-test-0000", "--speaker",
                          "drayden_via_call_agent", "--text-file", "-"], input="the call: " + msg, env=env,
                         capture_output=True, text=True)
    tk = json.loads(out.stdout)
    t0 = time.time()
    subprocess.run([sys.executable, str(HERE / "tap.py"), "add", "--speaker", "iris", "--text", "x"], env=env,
                   capture_output=True, text=True)
    tap_ms = (time.time() - t0) * 1000
    check("tap add returns fast", tk["ok"] and tap_ms < 1500, f"{tap_ms:.0f} ms")
    r = py(env, POLL % (0, True) + "out([(x['key'], x['source'].get('call_id'), x['text']) for x in landed])")
    check("tap row lands with call id, 'the call:' prefix stripped",
          any(k == tk["key"] and c == "call-test-0000" and t == msg for k, c, t in r), str(r)[:300])
    append_cap(sb, [cap_item("tALIAS", msg)])
    r = py(env, POLL % (0, True) + "out({'landed': [x['key'] for x in landed], 'alias': i.aliases.get('call:tALIAS')})")
    check("same message from capture becomes an alias, not a second line", r["landed"] == [] and r["alias"] == tk["key"], str(r))
    # a capture row the intake will never see (no entry_id -> quarantined) is repaired by the reconciler
    append_cap(sb, [{**cap_item(None, "[TEST LINE] row without entry id"), "entry_id": None}])
    code = (POLL % (0, True) + "import reconcile as RC\np=json.loads(C.CHAIN.read_text())\nr1=RC.run(i,p)\nr2=RC.run(i,p)\n"
            "import warm_thread as WT\nlive=WT.read_live()\n"
            "out({'r1': r1, 'r2': r2, 'dup': len(live)-len({x['key'] for x in live}), 'live_lines': len(live),"
            "'reb': len(WT.read_live(C.RECONCILE/'rebuild-latest.jsonl'))})")
    r = py(env, code)
    check("reconcile: missed call row repaired by append and flagged", r["r1"]["appended"]["call_repaired"] == 1, str(r["r1"]["appended"]))
    check("reconcile: field diffs 0, second run appends nothing, no dups",
          r["r1"]["field_diffs"] == 0 and r["r2"]["appended"]["chat"] == 0 and r["r2"]["appended"]["call_repaired"] == 0
          and r["dup"] == 0, f"diffs {r['r1']['field_diffs']}, r2 {r['r2']['appended']}, dup {r['dup']}")
    check("reconcile writes only warm/reconcile + appends (rebuild copy there)", r["reb"] > 0)
    return sb


def t_process_e2e():
    """The real demon process in the sandbox: tagged lines land live, SIGKILL mid-run, restart, graceful stop."""
    sb = sandbox()
    env = sb["env"]
    logf = open(sb["dir"] / "demon.out", "w")
    p = subprocess.Popen([sys.executable, str(HERE / "thread_holder.py"), "run"], env=env, cwd=str(HERE), stdout=logf, stderr=logf)
    time.sleep(3)
    append_cap(sb, [cap_item(f"tE2E{i}u", f"[TEST LINE e2e {i}] live smoke") for i in range(3)])
    subprocess.run([sys.executable, str(HERE / "tap.py"), "add", "--call", "call-test-e2e", "--speaker", "iris",
                    "--text", "[TEST LINE e2e] Iris reply via tap"], env=env, capture_output=True)
    t0 = time.time()
    landed = 0
    while time.time() - t0 < 10:
        live = [json.loads(x) for x in (sb["dir"] / "th/warm/warm_thread.jsonl").read_text().splitlines()]
        landed = sum(1 for x in live if "[TEST LINE e2e" in x["text"])
        if landed == 4:
            break
        time.sleep(0.25)
    lat = time.time() - t0
    check("e2e: demon lands tagged capture + tap lines live", landed == 4, f"{landed}/4 in {lat:.1f} s")
    os.kill(p.pid, signal.SIGKILL)
    p.wait()
    append_cap(sb, [cap_item(f"tE2EK{i}u", f"[TEST LINE e2e after kill {i}]") for i in range(2)])
    p = subprocess.Popen([sys.executable, str(HERE / "thread_holder.py"), "run"], env=env, cwd=str(HERE), stdout=logf, stderr=logf)
    time.sleep(5)
    p.send_signal(signal.SIGTERM)
    rc = p.wait(timeout=30)
    live = [json.loads(x) for x in (sb["dir"] / "th/warm/warm_thread.jsonl").read_text().splitlines()]
    keys = [x["key"] for x in live]
    st = json.loads((sb["dir"] / "th/state/flush.json").read_text())
    check("e2e: after SIGKILL + restart, new lines land, no duplicates",
          sum(1 for x in live if "[TEST LINE e2e" in x["text"]) == 6 and len(keys) == len(set(keys)), f"{len(keys)} lines")
    check("e2e: graceful SIGTERM flush", rc == 0 and "graceful stop" in str(st.get("flushed_by")), st.get("flushed_by"))
    hb = json.loads((sb["dir"] / "th/state/heartbeat.json").read_text())
    check("e2e: heartbeat carries intake status", "intake" in hb, str(hb.get("intake")))
    view = (sb["dir"] / "th/warm/warm_thread_view.md").read_text()
    check("e2e: view updated live with test lines", "[TEST LINE e2e" in view)
    return sb


if __name__ == "__main__":
    dirs = []
    for t in (t_incremental_equals_rebuild, t_crash_replay, t_bumps_and_cap, t_ordering_holdback_late_torn_quarantine,
              t_tap_alias_reconcile, t_process_e2e):
        try:
            dirs.append(t()["dir"])
        except Exception as e:  # noqa: BLE001
            check(t.__name__ + " (raised)", False, repr(e)[:800])
    ok = sum(1 for _, c, _ in RESULTS if c)
    print(f"\n{ok}/{len(RESULTS)} passed. Sandboxes: {[str(d) for d in dirs]}")
    sys.exit(0 if ok == len(RESULTS) else 1)
