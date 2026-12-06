#!/usr/bin/env python3
"""Call-files supersede tests (Dec 5, 2026). All in temp sandboxes (TH_HOME, TH_CAPTURE, TH_TEST_MW_DIR, TH_VOICE_CALLS):
copies of the capture, the weighted map and one real official call record (call-8fa7c205, Dec 4). Real files are only
read; the chain is only read. Run: python3 tests/test_callfiles.py"""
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
sys.path.insert(0, str(HERE / "tests"))
import test_live_intake as T  # noqa: E402  (sandbox/py/check helpers)

REAL_CALL = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/"
                 "call-8fa7c205-b227-484d-88ff-0795af15a291.json")
check, py = T.check, T.py


def sb_cf(floor="2026-12-04T00:00:00-07:00", keep_today=150):
    sb = T.sandbox(keep_today=keep_today)
    vc = sb["dir"] / "vc"
    vc.mkdir()
    sb["vc"] = vc
    sb["env"].update(TH_VOICE_CALLS=str(vc), TH_SUPERSEDE_FROM=floor)
    return sb


TICK = ("import intake as IN, callfiles as CF, warm_thread as WT, weighted_bridge as WB\n"
        "CF.SETTLE_S = %s\ni = IN.Intake()\nlanded0 = i.poll(force=True)\nres = CF.tick(i, force=True)\n")


def fmt(t):
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S MST")


def synth(sb, cid="call-test-aaaa", end_ago=30, relay_late=False, kw=""):
    """A small official-format record + matching capture relay rows in the sandbox."""
    now = time.time()
    s, e = now - 300, now - end_ago
    turns = [("user", f"Hey Iris, first thing {kw}", s + 10), ("assistant", "I'm here.", s + 12),
             ("user", f"Please check the build {kw}", s + 20), ("assistant", "Checking now.", s + 22),
             ("user", "And one more thing after.", s + 100), ("assistant", "Got it.", s + 102),
             ("user", "Okay, so it's safe for me to hang up?", e - 1)]
    rec = {"callId": cid, "agentId": "x", "startedAtMs": int(s * 1000), "endedAtMs": int(e * 1000), "ending": "hung-up",
           "turns": [{"id": f"turn-{i}", "speaker": sp, "text": tx, "atMs": int(t * 1000)} for i, (sp, tx, t) in enumerate(turns)],
           "nudges": [{"id": "nudge-1", "request": f"Drayden wants the build checked {kw}", "atMs": int((s + 25) * 1000),
                       "direction": "to-main"},
                      {"id": "nudge-2", "request": "surface whatever my work turns up", "atMs": int((s + 26) * 1000),
                       "direction": "to-voice"},
                      {"id": "nudge-3", "request": "Drayden added one more thing.", "atMs": int((s + 105) * 1000),
                       "direction": "to-main"}],
           "events": [], "toolCalls": []}
    rows = [T.cap_item(f"t{cid[-4:]}1u", f"Drayden wants the build checked {kw}", "relay", fmt(s + 27), 1)]
    if not relay_late:
        rows.append(T.cap_item(f"t{cid[-4:]}2u", "Drayden added one more thing.", "relay", fmt(s + 107), 2))
    rows.append(T.cap_item(f"t{cid[-4:]}3u", 'Perfect. What the user said on the call: "Okay, so it\'s safe for me to hang up?"',
                           "wrapup", fmt(e + 1), 3))
    rows.append(T.cap_item(f"t{cid[-4:]}4u", "The call ended. This channel is closed from now on.", "end", fmt(e + 1), 4))
    T.append_cap(sb, rows)
    (sb["vc"] / f"{cid}.json").write_text(json.dumps(rec))
    return rec


def t_real_replay():
    sb = sb_cf()
    shutil.copy2(REAL_CALL, sb["vc"] / REAL_CALL.name)
    rec = json.loads(REAL_CALL.read_text())
    before = (sb["dir"] / "th" / "warm" / "warm_thread.jsonl").read_bytes()
    r = py(sb["env"], TICK % 10 + (
        "live = WT.read_live()\nsup = C.read_json(C.SUPERSEDES, {})['supersedes']\nst = C.read_json(C.CALLFILES_STATE)\n"
        "lit = [x for x in live if x.get('fidelity') == 'literal']\n"
        "out({'landed': len(res['landed']) if res else 0, 'lit': len(lit), 'dray': sum(1 for x in lit if x['role']=='drayden'),"
        "'iris': sum(1 for x in lit if x['role']=='iris'), 'sup': len(sup), 'st': st['calls'],"
        "'ends_from_file': sum(1 for x in lit if x['kind']=='end'), 'keys': len({x['key'] for x in live}), 'n': len(live),"
        "'sup_kinds': sorted({v['relay_kind'] for v in sup.values()}),"
        "'relay_targets_live': sum(1 for k in sup if k in {x['key'] for x in live}),"
        "'aliases': len(C.read_json(C.ALIASES, {})['aliases'])})"))
    after = (sb["dir"] / "th" / "warm" / "warm_thread.jsonl").read_bytes()
    turns = [t for t in rec["turns"] if t["text"].strip()]
    tm = [n for n in rec["nudges"] if n["direction"] == "to-main"]
    st = r["st"][rec["callId"]]
    check("replay 8fa7c205: every non-empty turn lands once as a literal row", r["lit"] == len(turns) == r["landed"],
          f"{r['lit']} literal ({r['dray']} Drayden, {r['iris']} Iris spoken) of {len(turns)} turns")
    check("replay: relay rows superseded by alias, all to-main nudges matched", st["unmatched_count"] == 0 and
          r["sup"] >= 1 and r["relay_targets_live"] == r["sup"],
          f"{r['sup']} relay/wrap-up rows superseded of {len(tm)} to-main nudges; kinds {r['sup_kinds']}; status {st['status']}")
    check("replay: append-only (the warm thread before is a byte-identical prefix)", after.startswith(before),
          f"+{len(after) - len(before)} bytes")
    check("replay: no end row from the call file; no duplicate keys", r["ends_from_file"] == 0 and r["keys"] == r["n"])
    check("replay: aliases written literal -> relay", r["aliases"] > 0, f"{r['aliases']} alias records")
    r2 = py(sb["env"], TICK % 10 + "out({'res': res, 'n': len(WT.read_live())})")
    check("replay idempotent: second scan lands and supersedes nothing", r2["res"] is None and r2["n"] == r["n"])
    r3 = py(sb["env"], "import intake as IN, reconcile as RC\ni = IN.Intake()\np = json.loads(C.CHAIN.read_text())\n"
                       "rc = RC.run(i, p)\nrep = C.read_json(C.RECONCILE / 'last_report.json')\n"
                       "out({'rc': rc, 'lo': rep['live_only']})")
    check("reconcile after supersede: 0 field diffs, 0 repairs, literal rows classified (not 'other')",
          r3["rc"]["field_diffs"] == 0 and r3["rc"]["appended"]["call_repaired"] == 0 and r3["lo"]["callfile"] == r["lit"]
          and r3["lo"]["other_count"] == 0, f"{r3['lo']['callfile']} callfile live-only; other {r3['lo']['other_count']}")
    return sb


def t_synthetic():
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    rec = synth(sb)
    r = py(sb["env"], TICK % 10 + (
        "sup = C.read_json(C.SUPERSEDES, {})['supersedes']\n"
        "p = json.loads(C.CHAIN.read_text())\nmeta = WT.write_meta_view(WT.read_live(), p, None)\n"
        "view = '\\n'.join(l for l in C.WARM_VIEW.read_text().splitlines() if l.startswith('- ['))\n"
        "out({'landed': [x['key'] for x in res['landed']], 'sup': sup, 'open': meta['pointer']['last_call_open'],"
        "'counts': meta['counts'], 'view_lit': view.count('{literal}'), 'view_sup': view.count('{superseded by literal}')})"))
    sup = r["sup"]
    groups = sorted(len(v["literal_keys"]) for v in sup.values())
    check("synthetic: 7 literal rows land (4 Drayden, 3 Iris spoken)", len(r["landed"]) == 7)
    check("synthetic: relay 1 <- turns 0+2, relay 2 <- turn 4, wrap-up <- the hang-up turn; to-voice ignored",
          groups == [1, 1, 2] and {v["relay_kind"] for v in sup.values()} == {"relay", "wrapup"}, json.dumps(groups))
    check("view/meta: a literal turn after the end notice does not reopen the call", r["open"] is False)
    check("view/meta: literal + superseded tags and counts", r["view_lit"] >= 7 and r["view_sup"] == 3 and
          r["counts"]["literal_turns"] == 7 and r["counts"]["superseded_relays"] == 3)


def t_late_relay():
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    rec = synth(sb, cid="call-test-bbbb", relay_late=True)
    r = py(sb["env"], TICK % 10 + "st = C.read_json(C.CALLFILES_STATE)['calls']['call-test-bbbb']\n"
                                   "out({'st': st['status'], 'un': st['unmatched_count']})")
    check("late relay: call stays open for re-match (status waiting, 1 unmatched)", r["un"] == 1 and r["st"].startswith("waiting"),
          r["st"])
    s = rec["startedAtMs"] / 1000
    T.append_cap(sb, [T.cap_item("tbbbb2u", "Drayden added one more thing.", "relay", fmt(s + 107), 2)])
    r2 = py(sb["env"], TICK % 10 + "st = C.read_json(C.CALLFILES_STATE)['calls']['call-test-bbbb']\n"
                                    "out({'st': st['status'], 'un': st['unmatched_count'], 'new': res and res['calls'][0]['superseded_new'],"
                                    "'landed': res and len(res['landed'])})")
    check("late relay: superseded once it lands; no literal row lands twice", r2["un"] == 0 and r2["st"] == "complete"
          and r2["new"] == 1 and r2["landed"] == 0, json.dumps(r2))


def t_bumps():
    # relay counted first -> literal turns in its group never bump
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    T.append_cap(sb, [])
    rec = synth(sb, cid="call-test-cccc", kw="about the covenant", end_ago=3)   # not yet settled
    code = ("import intake as IN, callfiles as CF, weighted_bridge as WB, warm_thread as WT\nCF.SETTLE_S = 10\n"
            "st = C.load_state(); st['wb_counted'] = []\ni = IN.Intake()\nl = i.poll(force=True)\nWB.bookkeep(None, st)\n"
            "m1 = [e for e in json.loads(open(os.environ['TH_TEST_MW_DIR']+'/memory_weights.json').read())['entries'] if e['id']=='covenant'][0]['demon']\n"
            "time.sleep(%s)\nres = CF.tick(i, force=True)\nWB.bookkeep(None, st)\nWB.bookkeep(None, st)\n"
            "m2 = [e for e in json.loads(open(os.environ['TH_TEST_MW_DIR']+'/memory_weights.json').read())['entries'] if e['id']=='covenant'][0]['demon']\n"
            "ck = set(m2.get('counted_keys') or [])\n"
            "out({'h1': m1['hits'], 'h2': m2['hits'], 'b1': m1['bump'], 'b2': m2['bump'], 'res': bool(res),"
            "'relay_counted': 'call:tcccc1u' in ck, 'lit_counted': sorted(k for k in ck if k.startswith('callfile:')),"
            "'lit': [x['key'] for x in WT.read_live() if x.get('fidelity')=='literal' and 'covenant' in x['text']]})")
    r = py(sb["env"], "import time\n" + code % 11)
    check("bumps: relay counted first -> its literal turns (2 with the keyword) add no bump",
          r["res"] and len(r["lit"]) == 2 and r["relay_counted"] and not r["lit_counted"] and r["h2"] == r["h1"],
          json.dumps(r))
    # literal first (relay arrives later) -> the group counts once, relay skipped
    sb2 = sb_cf(floor="2026-12-05T00:00:00-07:00")
    rec2 = synth(sb2, cid="call-test-dddd", kw="about the covenant", relay_late=False)
    # strip the matching relay from the capture so the literal turns land first, then add the relay back
    capf = sb2["dir"] / "cap" / T.TODAY
    lines = capf.read_text().splitlines(keepends=True)
    keep = [ln for ln in lines if '"tdddd1u"' not in ln]
    capf.write_text("".join(keep))
    code2 = ("import intake as IN, callfiles as CF, weighted_bridge as WB, warm_thread as WT\nCF.SETTLE_S = 10\n"
             "st = C.load_state(); st['wb_counted'] = []\ni = IN.Intake()\ni.poll(force=True)\nres = CF.tick(i, force=True)\n"
             "WB.bookkeep(None, st)\n"
             "m1 = [e for e in json.loads(open(os.environ['TH_TEST_MW_DIR']+'/memory_weights.json').read())['entries'] if e['id']=='covenant'][0]['demon']\n"
             "open(%r,'a').write(%r)\ni.poll(force=True)\nres2 = CF.tick(i, force=True)\nWB.bookkeep(None, st)\n"
             "m2 = [e for e in json.loads(open(os.environ['TH_TEST_MW_DIR']+'/memory_weights.json').read())['entries'] if e['id']=='covenant'][0]['demon']\n"
             "ck = set(m2.get('counted_keys') or [])\n"
             "out({'h1': m1['hits'], 'h2': m2['hits'], 'sup2': res2 and res2['calls'][0]['superseded_new'], 'base_hits': %d,"
             "'lit_counted': sorted(k for k in ck if k.startswith('callfile:call-test-dddd')), 'relay_counted': 'call:tdddd1u' in ck})")
    base = py(sb2["env"], "import json\nout(0)")
    relay_line = [ln for ln in lines if '"tdddd1u"' in ln][0]
    r2 = py(sb2["env"], code2 % (str(capf), relay_line, 0))
    check("bumps: literal turns first -> the 2 keyword turns in one group count ONCE; the late relay never counts",
          r2["sup2"] == 1 and r2["h2"] == r2["h1"] and len(r2["lit_counted"]) == 1 and not r2["relay_counted"],
          json.dumps(r2))


def t_floor_settle_partial():
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    old = json.loads(REAL_CALL.read_text())
    shutil.copy2(REAL_CALL, sb["vc"] / REAL_CALL.name)        # Dec 4 record, mtime Dec 4 -> below the floor
    os.utime(sb["vc"] / REAL_CALL.name)                        # even with a fresh mtime, endedAtMs is below the floor
    synth(sb, cid="call-test-eeee", end_ago=2)                 # just ended: not settled
    (sb["vc"] / "call-test-ffff.json").write_text('{"callId": "call-test-ffff", "turns": [')   # partial write
    r = py(sb["env"], TICK % 10 + "st = C.read_json(C.CALLFILES_STATE)\n"
                                   "out({'res': res, 'calls': st['calls'], 'skipped': st.get('skipped_last'),"
                                   "'q': C.QUARANTINE.exists() and C.QUARANTINE.read_text().count('callfile')})")
    calls = r["calls"]
    check("floor: an older call is not backfilled (marked below_floor, read once)",
          calls.get(REAL_CALL.stem, {}).get("below_floor") is True and r["res"] is None)
    check("settle: a call that ended 2 s ago waits for SETTLE_S", "call-test-eeee" not in calls)
    check("partial file: skipped and retried, never quarantined", any("bad json" in s["why"] for s in r["skipped"] or [])
          and not r["q"])


def t_crash():
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    synth(sb, cid="call-test-gggg")
    env = {**sb["env"], "TH_TEST_CRASH_AFTER_APPEND": "callfile_intake"}
    warm = sb["dir"] / "th" / "warm" / "warm_thread.jsonl"
    p = subprocess.run([sys.executable, "-c", T.PRE + "import intake as IN, callfiles as CF\nCF.SETTLE_S=10\n"
                        "i = IN.Intake()\ni.poll(force=True)\ni._commit_cursor()\nCF.tick(i, force=True)\n"],
                       env=env, capture_output=True, text=True, cwd=str(HERE))
    size_crash = warm.stat().st_size
    r = py(sb["env"], "import intake as IN, callfiles as CF, warm_thread as WT\nCF.SETTLE_S=10\nrec = IN.recover_wal()\n"
                      "i = IN.Intake()\nres = CF.tick(i, force=True)\nlive = WT.read_live()\n"
                      "out({'rec': rec, 'landed': len(res['landed']) if res else 0, 'lit': sum(1 for x in live if x.get('fidelity')=='literal'),"
                      "'dups': len(live) - len({x['key'] for x in live})})")
    check("crash mid callfile append: recovery truncates back, rows land once on the next scan",
          p.returncode == 9 and r["rec"] and r["rec"][0]["truncated_bytes"] > 0 and r["landed"] == 7 and r["lit"] == 7
          and r["dups"] == 0, json.dumps(r)[:300])


def t_e2e():
    sb = sb_cf(floor="2026-12-05T00:00:00-07:00")
    env = sb["env"]
    proc = subprocess.Popen([sys.executable, str(HERE / "thread_holder.py"), "run"], env=env, cwd=str(HERE),
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        time.sleep(4)
        t0 = time.time()
        synth(sb, cid="call-test-hhhh", end_ago=15)
        warm = sb["dir"] / "th" / "warm" / "warm_thread.jsonl"
        got = 0
        while time.time() - t0 < 20:
            got = sum(1 for ln in warm.read_text().splitlines() if "callfile:call-test-hhhh" in ln)
            cst = (json.loads((sb["dir"] / "th" / "state" / "callfiles.json").read_text())["calls"].get("call-test-hhhh", {})
                   if (sb["dir"] / "th" / "state" / "callfiles.json").exists() else {})
            if got >= 7 and cst.get("status") == "complete":
                break
            time.sleep(0.5)
        dt = time.time() - t0
        hb = json.loads((sb["dir"] / "th" / "state" / "heartbeat.json").read_text())
        check("e2e: running demon lands a new call file's literal turns and supersedes", got == 7 and
              cst.get("status") == "complete" and cst.get("superseded_relays") == 3,
              f"{got} rows, {cst.get('superseded_relays')} superseded, {cst.get('status')} in {dt:.1f} s; "
              f"heartbeat intake {hb.get('intake', {}).get('status')}")
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=20)
    st = json.loads((sb["dir"] / "th" / "state" / "flush.json").read_text())
    check("e2e: graceful stop; flush records callfile totals", proc.returncode == 0 and
          st.get("intake", {}).get("callfile_landed_total") == 7, str(st.get("intake", {}).get("callfiles_last"))[:200])


if __name__ == "__main__":
    for fn in (t_real_replay, t_synthetic, t_late_relay, t_bumps, t_floor_settle_partial, t_crash, t_e2e):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            check(fn.__name__ + " raised", False, repr(e)[:600])
    ok = sum(1 for _, c, _ in T.RESULTS if c)
    print(f"\n{ok}/{len(T.RESULTS)} passed.")
    sys.exit(0 if ok == len(T.RESULTS) else 1)
