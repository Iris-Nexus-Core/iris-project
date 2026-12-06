#!/usr/bin/env python3
"""Isolated tests for awareness_core_app_voice. Must be started with API_LOOP_DIR set to a
directory that is NOT the live api_loop_state. Never imports until that check passes.
Run via the wrapper in the same folder as this file's comments at the bottom, or:

  API_LOOP_DIR=/workspace/iris/jobs/voice-ownership/api_loop_state/dryrun-app-boundary/run \
  CURSOR_CONVERSATION_ID=4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82 \
  python3 tests/test_app_voice_boundary.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

LIVE = Path("/workspace/iris/jobs/voice-ownership/api_loop_state").resolve()
IRIS = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"
SRC_PACKET = LIVE / "awareness_chain.json"
BLOCKED = "ce428c54-b40f-448d-8bf9-f177378b26a3"
OK_CALL = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_CALL = "11111111-2222-3333-4444-555555555555"

raw_dir = os.environ.get("API_LOOP_DIR", "").strip()
if not raw_dir:
    sys.exit("refusing to run: API_LOOP_DIR is unset (will not use the live state dir)")
DIR = Path(raw_dir).resolve()
if DIR == LIVE:
    sys.exit(f"refusing to run: API_LOOP_DIR is the live state dir ({DIR})")
if not str(DIR).startswith(str(LIVE / "dryrun-app-boundary")) and "dryrun-app-boundary" not in str(DIR):
    # still allow any dir that is not live, but require it exist as a dry run path under workspace
    if not str(DIR).startswith("/workspace/iris/jobs/voice-ownership/"):
        sys.exit(f"refusing to run: unexpected API_LOOP_DIR {DIR}")

# 2026-12-05: the close commit rebuilds the epicenter. Point every epicenter write path at the dry-run dir BEFORE
# any import, so this test can never write the live hot/epicenter.md, its .prev, or the live ledger.
(DIR / "epicenter").mkdir(parents=True, exist_ok=True)
os.environ["EPICENTER_PATH"] = str(DIR / "epicenter" / "epicenter.md")
os.environ["EPICENTER_LEDGER"] = str(DIR / "epicenter" / "epicenter_ledger.jsonl")
os.environ["EPICENTER_CLOSED"] = str(DIR / "epicenter" / "last_call_closed.json")

# Safe to import: api_loop.DIR is taken from env at import.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/workspace/iris/core")
from context_packager import api_loop as AL  # noqa: E402
from context_packager import awareness_core_chat as ACC  # noqa: E402
from context_packager import awareness_core_app_voice as AV  # noqa: E402

if Path(AL.DIR).resolve() == LIVE:
    sys.exit("refusing: api_loop.DIR resolved to the live state dir after import")
import epicenter as _EP  # noqa: E402
_LIVE_EPI = Path("/workspace/iris/ai-memory/hot/epicenter.md").resolve()
if Path(_EP.paths()["buf"]).resolve() == _LIVE_EPI or not str(Path(_EP.paths()["buf"]).resolve()).startswith(str(DIR)):
    sys.exit("refusing: epicenter path is not inside the dry-run dir (would write the live epicenter)")

FAILS = []


def rec(name, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    print(f"{status}  {name}" + (f"  -- {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def load_packet():
    p = DIR / "awareness_chain.json"
    return json.loads(p.read_text(encoding="utf-8")), p.read_bytes(), p.stat()


def reset_dir():
    if DIR.exists():
        for p in DIR.iterdir():
            if p.is_file():
                p.unlink()
    DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SRC_PACKET, DIR / "awareness_chain.json")
    # copy2 preserves mtime of the source; that's fine for a copy. Live file is not this path.


def jsonl_lines(name="awareness_core_chat.jsonl"):
    p = DIR / name
    if not p.is_file():
        return []
    return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def as_iris():
    os.environ["CURSOR_CONVERSATION_ID"] = IRIS


def main():
    print("API_LOOP_DIR", DIR)
    print("AL.DIR", Path(AL.DIR).resolve())
    print("live packet left untouched at", SRC_PACKET)

    # --- unauthorized: do not call receive/commit, no hold, packet unchanged ---
    reset_dir()
    _, before, _ = load_packet()
    os.environ["CURSOR_CONVERSATION_ID"] = "sand-subagent-9e1ef0ca-e492-5e4d-102a-e11fff1df127"
    r = AV.open_call(OK_CALL)
    rec("unauth sand-sub open refused", r.get("ok") is False and r.get("authorized") is False, r.get("reason"))
    rec("unauth sand-sub did not arm", r.get("armed") is False and not (DIR / AV.HOLD_NAME).exists())
    rec("unauth sand-sub no receive log", jsonl_lines() == [])
    rec("unauth sand-sub packet bytes unchanged", load_packet()[1] == before)

    os.environ["CURSOR_CONVERSATION_ID"] = "00000000-1111-2222-3333-444444444444"
    r = AV.open_call(OK_CALL)
    rec("unauth other-bot open refused", r.get("ok") is False and r.get("authorized") is False)

    os.environ.pop("CURSOR_CONVERSATION_ID", None)
    r = AV.close_call(OK_CALL, "his", "reply")
    rec("unauth unset close refused", r.get("ok") is False and r.get("authorized") is False)
    rec("unauth unset close did not write", load_packet()[1] == before and not r.get("written"))

    # --- authorized the way this Iris's own shell would be ---
    as_iris()
    rec("authorized() this Iris", ACC.authorized()[0] is True, ACC.authorized()[2])

    # --- blocked current call: no receive, no write ---
    reset_dir()
    _, before, _ = load_packet()
    as_iris()
    for raw in (BLOCKED, "voice:call-" + BLOCKED, "call-" + BLOCKED, BLOCKED.upper()):
        r = AV.open_call(raw)
        rec(f"blocked open refused ({raw[:24]}…)" if len(raw) > 24 else f"blocked open refused ({raw})",
            r.get("ok") is False and r.get("blocked") is True, r.get("reason", "")[:80])
        r2 = AV.close_call(raw, "his words", "a reply")
        rec("blocked close refused", r2.get("ok") is False and r2.get("blocked") is True)
    rec("blocked: no hold, no log, packet unchanged",
        not (DIR / AV.HOLD_NAME).exists() and jsonl_lines() == [] and load_packet()[1] == before)

    # --- open happy path ---
    reset_dir()
    pkt, before, _ = load_packet()
    as_iris()
    r = AV.open_call("voice:call-" + OK_CALL)
    rec("open ok", r.get("ok") is True and r.get("armed") is True and r.get("written") is False)
    rec("open sha is live cycle-1 sha", r.get("sha") == "ba35b7b326d1caf4" and r.get("cycle") == 1)
    rec("open packet bytes unchanged", load_packet()[1] == before)
    rec("open wrote hold", (DIR / AV.HOLD_NAME).is_file() and AV.read_hold().get("open_sha") == "ba35b7b326d1caf4")
    rec("open receive log one packet line",
        len(jsonl_lines()) == 1 and json.loads(jsonl_lines()[0]).get("event") == "receive"
        and json.loads(jsonl_lines()[0]).get("sha") == "ba35b7b326d1caf4")
    rec("open lock() still false (hold not wired into lock)",
        ACC.lock()["locked"] is False, ACC.lock()["why"])
    rec("app_call_holds_chain true in the new module", AV.app_call_holds_chain()["holding"] is True)

    r2 = AV.open_call(OK_CALL)
    rec("re-open same call refused, no second receive",
        r2.get("ok") is False and len(jsonl_lines()) == 1 and load_packet()[1] == before)

    r3 = AV.open_call(OTHER_CALL)
    rec("open second call while holding refused", r3.get("ok") is False and "already holds" in (r3.get("reason") or ""))

    # close without texts
    r4 = AV.close_call(OK_CALL)
    rec("close without his/reply refused, packet unchanged, hold stays",
        r4.get("ok") is False and "no silent default" in (r4.get("reason") or "")
        and load_packet()[1] == before and AV.read_hold() is not None)
    r5 = AV.close_call(OK_CALL, "only him", "")
    rec("close with empty reply refused", r5.get("ok") is False and load_packet()[1] == before)

    # sha mismatch: write a different packet in place, close must not overwrite with commit
    tampered = dict(pkt)
    tampered["his_last"] = "tampered mid-call text that would change the sha"
    # keep a syntactically valid packet; sha field left stale so body sha moves
    (DIR / "awareness_chain.json").write_text(json.dumps(tampered, ensure_ascii=False, indent=1), encoding="utf-8")
    moved_bytes = (DIR / "awareness_chain.json").read_bytes()
    r6 = AV.close_call(OK_CALL, "his close words", "my close reply")
    rec("close sha-mismatch refused",
        r6.get("ok") is False and "sha mismatch" in (r6.get("reason") or "") and r6.get("hold_still") is True)
    rec("close sha-mismatch left the (moved) file as it was, no commit write",
        (DIR / "awareness_chain.json").read_bytes() == moved_bytes)

    # --- successful close on a fresh copy ---
    reset_dir()
    pkt, before, _ = load_packet()
    as_iris()
    o = AV.open_call(OK_CALL)
    rec("fresh open for close test", o.get("ok") is True and o.get("sha") == pkt["sha"])
    his = "This is the close-commit test of his words for the isolated boundary hook."
    reply = "This is the close-commit test of my reply; it must be supplied explicitly, never invented."
    c = AV.close_call(OK_CALL, his, reply)
    rec("close commit wrote", c.get("ok") is True and c.get("written") is True, f"cycle={c.get('cycle')} sha={c.get('sha')}")
    rec("close session is chat, not the app call id", c.get("session") == "chat")
    rec("close hold cleared", AV.read_hold() is None)
    after, after_bytes, _ = load_packet()
    rec("close advanced cycle to 2", after.get("cycle") == 2)
    rec("close prev sha was open sha", c.get("prev_sha") == "ba35b7b326d1caf4")
    rec("close his_last clipped from supplied his_words (not a default)",
        after.get("his_last", "").startswith("This is the close-commit test of his words"))
    rec("close my_last from supplied reply",
        after.get("my_last", "").startswith("This is the close-commit test of my reply"))
    rec("close wrote a new sha, packet bytes changed vs cycle 1",
        after.get("sha") and after.get("sha") != "ba35b7b326d1caf4" and after_bytes != before)
    print("---- exact awareness_chain.json a close commit wrote in isolation ----")
    print(json.dumps(after, ensure_ascii=False, indent=1))
    print("---- end exact packet ----")
    rec("commit log has a write line in the isolated dir only",
        any(json.loads(ln).get("event") == "write" for ln in jsonl_lines()))

    # --- integrity hole demo: mid-hold chat commit() still writes because lock() is unchanged ---
    reset_dir()
    as_iris()
    o = AV.open_call(OK_CALL)
    mid = ACC.commit(o["sha"], "mid-call chat his words", "mid-call chat reply")
    rec("HOLE: awareness_core_chat.commit still writes while app call is marked holding (lock not wired)",
        mid.get("ok") is True and mid.get("written") is True,
        f"new sha={mid.get('sha')} (this is the known hole, not a failure of the hook)")
    # The rec() above treats write-as-True as PASS of the demonstration. Call it out clearly.
    rec("after mid-chat write, close with the original open sha refuses",
        AV.close_call(OK_CALL, "later close his", "later close reply").get("ok") is False)

    # --- lock() with no hold still false given current stopped call_state (chat commit path still open) ---
    reset_dir()
    as_iris()
    rec("lock() false when no app hold and call_state stopped / no voice_loop run",
        ACC.lock()["locked"] is False and AV.app_call_holds_chain()["holding"] is False,
        ACC.lock()["why"])

    print()
    if FAILS:
        print(f"{len(FAILS)} FAILED:", ", ".join(FAILS))
        return 1
    print("all isolated checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
