"""Weekly self-review as its own chain cycle — the first working example of the pattern (call 06754e34, 3:55 PM MST).

The ONE narrow exception to the demon being read-only on the chain. Path: awareness_core_chat.receive() then .commit()
in the same run, sha-gated, never a raw write. Skips (retry hourly) when anything holds the chain:
  * awareness_core_chat.lock()            voice_loop running / call_state live
  * app voice hold                        awareness_core_app_voice.app_call_holds_chain() (armed by open_call)
  * voice call appears open               newest live-capture item is not an end-of-call notice and is < 45 min old
  * close-out in progress                 non-blocking probe of .chat_closeout.lock / .awareness_core_chat.lock
  * chain just moved                      chain written < 10 min ago (a close-out sequence may still be running)
Authorization is unchanged: commit() only accepts this Iris agent. The demon never sets or fakes that id. If the
demon's process is not authorized, the review is staged under self_review/pending/ and Iris commits it from her own
turn with `thread_holder.py self-review --commit-pending` (same gate, same receive->commit).
Chain backup before the first self-review commit: /workspace/iris/jobs/backup/self-review-first-<ts>/.
Known limit (not changed here): commit() writes session "chat" and sets his_last to the given words; the label is
carried in his_words and in the chat_self_review layer.
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import common as C

SR_DIR = C.HOME / "self_review"
REVIEWS, PENDING = SR_DIR / "reviews", SR_DIR / "pending"
for _d in (REVIEWS, PENDING):
    _d.mkdir(parents=True, exist_ok=True)
WEEK, RETRY = timedelta(days=7), timedelta(hours=1)
CALL_OPEN_MIN, CHAIN_QUIET_MIN = 45, 10
HIS = ("[self-review cycle — thread holder demon weekly review of the warm thread; NOT Drayden's words. "
       "His last words stay in the previous cycle's his_last and verbatim in the warm thread.]")


def _now():
    return datetime.now().astimezone()


def _log_events(since: str | None) -> dict:
    ev = {}
    for f in (C.LOG, C.LOGS / "watchdog.log.jsonl"):
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if since and r.get("at", "") < since:
                continue
            ev[r.get("event")] = ev.get(r.get("event"), 0) + 1
    return ev


def build_review(state: dict) -> dict:
    import warm_thread as WT
    since = state.get("last_self_review_at_s")
    meta = C.read_json(C.WARM_META, {}) or {}
    src = WT.call_rows() + WT.chat_rows()
    keys = set()
    for line in C.WARM.read_text(encoding="utf-8").splitlines() if C.WARM.exists() else []:
        keys.add(json.loads(line)["key"])
    gaps = [r["key"] for r in src if r["key"] not in keys]
    w = C.read_json(C.IRIS / "ai-memory" / "memory_weights.json", {}) or {}
    drift = {e["id"]: {"seed": e.get("importance_seed", e.get("importance")), "now": e.get("importance"),
                       "hits": (e.get("demon") or {}).get("hits"), "D": ((e.get("demon") or {}).get("assess") or {}).get("D"),
                       "review": "pending Drayden"} for e in w.get("entries", [])}
    ev = _log_events(since)
    return {"schema": 1, "kind": "self-review", "label": "Thread holder demon — weekly self-review (template instance)",
            "built_at": C.now_s(), "period_from": since or state.get("first_boot_at") or "first review",
            "warm_thread": {"lines": (meta.get("counts") or {}).get("lines"), "source_rows_now": len(src),
                            "gaps_now": len(gaps), "gap_keys_sample": gaps[:10],
                            "by_surface": (meta.get("counts") or {}).get("by_surface"),
                            "last_build_at": state.get("last_build_at"), "pointer": meta.get("pointer", {}).get("chain_sha")},
            "process": {"boots": state.get("boots"), "wal_replays": state.get("wal_replays", 0),
                        "events": ev, "restarts": ev.get("restart", 0), "recycles": ev.get("recycle_done", 0),
                        "recycle_failures": ev.get("recycle_failed", 0)},
            "weighted_map": drift,
            "note": "Written by the demon from its own logs and files; Iris and Drayden read it, it decides nothing."}


def gate(capture_dir: Path | None = None, archive_dir: Path | None = None) -> dict:
    sys.path.insert(0, str(C.VO))
    from context_packager import awareness_core_chat as ACC
    from context_packager import api_loop as AL
    from context_packager import awareness_core_app_voice as AV
    why = []
    lk = ACC.lock()
    if lk.get("locked"):
        why.append("live call lock: " + lk["why"])
    h = AV.app_call_holds_chain()
    if h.get("holding"):
        why.append("app voice hold: " + h["why"])
    cap = capture_dir or C.CAPTURE
    last = None
    for f in sorted(cap.glob("day-*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") == "item":
                last = d
    if last and last.get("kind") != "end":
        try:
            t = datetime.strptime(last["time"].replace(" MST", ""), "%Y-%m-%d %H:%M:%S")
            age = (datetime.now() - t).total_seconds() / 60
            if age < CALL_OPEN_MIN:
                why.append(f"voice call appears open: newest capture item {last.get('entry_id')} ({last.get('kind')}) "
                           f"{age:.0f} min old, no end-of-call notice after it")
        except Exception:
            pass
    for lf in ((archive_dir or C.CHAT_ARCHIVE) / ".chat_closeout.lock", AL.DIR / ".awareness_core_chat.lock"):
        if lf.exists():
            with open(lf, "r") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh, fcntl.LOCK_UN)
                except BlockingIOError:
                    why.append(f"close-out in progress ({lf.name} held)")
    st = AL.DIR / "awareness_chain.json"
    if st.exists():
        age = (datetime.now().timestamp() - st.stat().st_mtime) / 60
        if age < CHAIN_QUIET_MIN:
            why.append(f"chain written {age:.1f} min ago (< {CHAIN_QUIET_MIN}); a close-out sequence may still be running")
    return {"free": not why, "why": why or ["nothing holds the chain"], "chain_dir": str(AL.DIR)}


def _reply(rv: dict) -> str:
    wt, pr = rv["warm_thread"], rv["process"]
    return (f"Thread holder demon weekly self-review ({rv['built_at']}): warm thread {wt['lines']} lines verbatim, "
            f"{wt['gaps_now']} source rows not yet held; boots {pr['boots']}, restarts {pr['restarts']}, "
            f"recycles {pr['recycles']} (failed {pr['recycle_failures']}), WAL replays {pr['wal_replays']}. "
            "Weighted map drift in the chat_self_review layer, pending Drayden.")


def try_commit(rv: dict, state: dict) -> dict:
    sys.path.insert(0, str(C.VO))
    from context_packager import awareness_core_chat as ACC
    from context_packager import api_loop as AL
    if not ACC.authorized()[0]:
        p = PENDING / f"review-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        C.write_json(p, rv)
        return {"ok": False, "written": False, "reason": "process not authorized as this Iris; staged for Iris to commit",
                "pending": str(p)}
    if AL.DIR.resolve() == (C.VO / "api_loop_state").resolve() and not state.get("self_review_backup"):
        d = C.IRIS / "jobs" / "backup" / f"self-review-first-{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
        d.mkdir(parents=True, exist_ok=True)
        for n in ("awareness_chain.json", "awareness_core_chat.jsonl"):
            if (AL.DIR / n).exists():
                shutil.copy2(AL.DIR / n, d / n)
        state["self_review_backup"] = str(d)
    r = ACC.receive()
    if not r.get("packet"):
        return {"ok": False, "written": False, "reason": "receive returned no packet"}
    res = ACC.commit(r["sha"], HIS, _reply(rv), layers={"chat_self_review": rv})
    res["received_sha"] = r["sha"]
    return res


def maybe_run(state: dict) -> dict:
    due = state.get("next_self_review_at")
    if not due or _now() < datetime.fromisoformat(due):
        return state
    C.wal_append("self_review_attempt", {"due": due})
    g = gate()
    if not g["free"]:
        state["next_self_review_at"] = (_now() + RETRY).isoformat(timespec="seconds")
        C.log("self_review_skip", why=g["why"], retry_at=state["next_self_review_at"])
        C.flush_state(state)
        return state
    rv = build_review(state)
    C.write_json(REVIEWS / f"review-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json", rv)
    res = try_commit(rv, state)
    if res.get("written"):
        state["last_self_review_at_s"] = C.now_s()
        state["next_self_review_at"] = (_now() + WEEK).isoformat(timespec="seconds")
    elif res.get("pending"):
        state["self_review_pending"] = res["pending"]
        state["next_self_review_at"] = (_now() + WEEK).isoformat(timespec="seconds")
    else:
        state["next_self_review_at"] = (_now() + RETRY).isoformat(timespec="seconds")
    C.log("self_review_result", result={k: v for k, v in res.items() if k != "packet"},
          next=state["next_self_review_at"])
    C.flush_state(state)
    return state


# ------------------------------------------------------------------ verification helpers (no live chain write)
TEST_CODE = r'''
import json, os, sys
from pathlib import Path
T = Path(os.environ["TH_TEST_ROOT"])
LIVE = Path("/workspace/iris/jobs/voice-ownership/api_loop_state").resolve()
for k in ("API_LOOP_DIR", "EPICENTER_PATH", "EPICENTER_LEDGER", "EPICENTER_CLOSED", "EPICENTER_CAPTURE_DIR", "CHAT_ARCHIVE_DIR"):
    assert T in Path(os.environ[k]).resolve().parents or Path(os.environ[k]).resolve() == T, k
sys.path.insert(0, "/workspace/iris/jobs/voice-ownership"); sys.path.insert(0, "/workspace/iris/jobs/thread-holder")
from context_packager import api_loop as AL
assert AL.DIR.resolve() != LIVE and T in AL.DIR.resolve().parents, "refusing: chain dir is live"
import self_review as SR, common as C
before = json.loads((AL.DIR / "awareness_chain.json").read_text())
os.utime(AL.DIR / "awareness_chain.json", (0, 0))          # copy is old -> quiet-window check passes
out = {"before": {"cycle": before["cycle"], "sha": before["sha"]}}
(AL.DIR / "app_voice_hold.json").write_text(json.dumps({"status": "holding", "call_id": "test-call", "open_sha": before["sha"]}))
out["gate_with_hold"] = SR.gate(Path(os.environ["EPICENTER_CAPTURE_DIR"]), Path(os.environ["CHAT_ARCHIVE_DIR"]))
(AL.DIR / "app_voice_hold.json").unlink()
g = SR.gate(Path(os.environ["EPICENTER_CAPTURE_DIR"]), Path(os.environ["CHAT_ARCHIVE_DIR"]))
out["gate_free"] = g
rv = json.loads(Path(os.environ["TH_REVIEW"]).read_text())
res = SR.try_commit(rv, {"self_review_backup": "n/a (temp copy)"}) if g["free"] else {"skipped": g["why"]}
after = json.loads((AL.DIR / "awareness_chain.json").read_text())
out["commit"] = {k: v for k, v in res.items()}
out["after"] = {"cycle": after["cycle"], "sha": after["sha"], "chain(prev)": after["chain"], "session": after["session"],
                "has_chat_self_review": "chat_self_review" in after, "label": (after.get("chat_self_review") or {}).get("label"),
                "his_last": after["his_last"][:90]}
out["linked"] = after["chain"] == before["sha"] and after["cycle"] == before["cycle"] + 1
print(json.dumps(out, indent=1, ensure_ascii=False))
'''


def test_copy(rv: dict) -> dict:
    T = Path(tempfile.mkdtemp(prefix="th-selfreview-test-"))
    (T / "api_loop_state").mkdir()
    for n in ("awareness_chain.json", "awareness_core_chat.jsonl"):
        shutil.copy2(C.VO / "api_loop_state" / n, T / "api_loop_state" / n)
    (T / "epicenter").mkdir(); (T / "capture").mkdir()
    shutil.copy2(C.EPICENTER, T / "epicenter" / "epicenter.md")
    shutil.copytree(C.CHAT_ARCHIVE, T / "chat_archive")
    (T / "review.json").write_text(json.dumps(rv, ensure_ascii=False))
    env = dict(os.environ, TH_TEST_ROOT=str(T), TH_REVIEW=str(T / "review.json"), API_LOOP_DIR=str(T / "api_loop_state"),
               EPICENTER_PATH=str(T / "epicenter" / "epicenter.md"), EPICENTER_LEDGER=str(T / "epicenter" / "ledger.jsonl"),
               EPICENTER_CLOSED=str(T / "epicenter" / "last_call_closed.json"), EPICENTER_CAPTURE_DIR=str(T / "capture"),
               CHAT_ARCHIVE_DIR=str(T / "chat_archive"),
               # same pattern as context_packager tests/test_chat_closeout.py: Iris's id, isolated temp dirs only
               CURSOR_CONVERSATION_ID="4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82")
    p = subprocess.run([sys.executable, "-c", TEST_CODE], env=env, capture_output=True, text=True, timeout=120)
    return {"temp_root": str(T), "rc": p.returncode, "out": p.stdout[-6000:], "err": p.stderr[-2000:]}


def cli(a: list) -> int:
    state = C.load_state()
    if "--commit-pending" in a:
        g = gate()
        if not g["free"]:
            print(json.dumps({"skipped": g["why"]}, indent=1)); return 1
        rv = build_review(state)
        res = try_commit(rv, state)
        if res.get("written"):
            st = C.load_state(); st.update(last_self_review_at_s=C.now_s(), self_review_pending=None,
                                           next_self_review_at=(_now() + WEEK).isoformat(timespec="seconds"))
            C.flush_state(st)
        print(json.dumps(res, indent=1, ensure_ascii=False, default=str)); return 0
    rv = build_review(state)
    C.write_json(SR_DIR / "dry_run_review.json", rv)
    out = {"review": rv, "reply_text": _reply(rv), "gate_live": gate(), "would": None,
           "next_scheduled": state.get("next_self_review_at")}
    out["would"] = "commit via receive->commit" if out["gate_live"]["free"] else "SKIP and retry in 1 hour"
    if "--test-copy" in a:
        out["test_copy"] = test_copy(rv)
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    return 0
