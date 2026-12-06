#!/usr/bin/env python3
"""Isolated tests for chat_closeout (2026-12-05, Drayden t4110u build). Fully isolated by construction:
the script makes its own temp dir and points EVERY write path there BEFORE importing anything:
API_LOOP_DIR (chain), CHAT_ARCHIVE_DIR (archive), EPICENTER_PATH / _LEDGER / _CLOSED (epicenter),
EPICENTER_CAPTURE_DIR (empty capture). It refuses to run if any of them resolves to a live path, and checks again
after import. The live chain is only READ once (copied as the starting packet). Live-call detection is simulated
in-process (lock() patched / an app hold file in the temp dir); the live launcher call_state is only read.

  python3 /workspace/iris/jobs/voice-ownership/tests/test_chat_closeout.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

IRIS = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"
LIVE_CHAIN_DIR = Path("/workspace/iris/jobs/voice-ownership/api_loop_state").resolve()
LIVE_PACKET = LIVE_CHAIN_DIR / "awareness_chain.json"
LIVE_EPI = Path("/workspace/iris/ai-memory/hot/epicenter.md").resolve()
LIVE_ARCH = Path("/workspace/iris/ai-memory/chat_archive").resolve()

T = Path(tempfile.mkdtemp(prefix="chat-closeout-test-"))
env = {"API_LOOP_DIR": T / "api_loop_state", "CHAT_ARCHIVE_DIR": T / "chat_archive",
       "EPICENTER_PATH": T / "epicenter" / "epicenter.md", "EPICENTER_LEDGER": T / "epicenter" / "ledger.jsonl",
       "EPICENTER_CLOSED": T / "epicenter" / "last_call_closed.json", "EPICENTER_CAPTURE_DIR": T / "capture"}
for k, v in env.items():
    if str(v.resolve()).startswith(("/workspace/iris/ai-memory", str(LIVE_CHAIN_DIR))) or not str(v).startswith(str(T)):
        sys.exit(f"refusing: {k} would be live ({v})")
    os.environ[k] = str(v)
for d in ("api_loop_state", "chat_archive", "epicenter", "capture"):
    (T / d).mkdir(parents=True, exist_ok=True)
os.environ["CURSOR_CONVERSATION_ID"] = IRIS
live_before = hashlib.sha256(LIVE_PACKET.read_bytes()).hexdigest()
shutil.copy2(LIVE_PACKET, T / "api_loop_state" / "awareness_chain.json")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/workspace/iris/core")
from context_packager import api_loop as AL  # noqa: E402
from context_packager import awareness_core_chat as ACC  # noqa: E402
from context_packager import chat_closeout as CCO  # noqa: E402
import epicenter as EP  # noqa: E402

for name, p in (("chain", AL.DIR), ("archive", CCO.ARCHIVE), ("epicenter", EP.paths()["buf"])):
    if not str(Path(p).resolve()).startswith(str(T)):
        sys.exit(f"refusing after import: {name} path {p} is not inside {T}")
assert CCO.dir_mode()["mode"] == "dry", CCO.dir_mode()

ACC.lock = lambda: {"locked": False, "why": "test: patched unlocked"}  # never depend on a real call during tests
FAILS, PASSES = [], []


def rec(name, ok, detail=""):
    (PASSES if ok else FAILS).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def wl(path, rows):
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return str(path)


def wj(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


def rsha():
    return ACC.receive()["sha"]


M = [{"address": "t1u", "time": "2026-12-05 13:40:00 MST", "speaker": "drayden", "text": "Let's rename the file.  (two spaces kept)"},
     {"address": "t1a", "time": "2026-12-05 13:40:30 MST", "speaker": "iris", "text": "I'd keep a symlink through one backup.\nSecond line kept."},
     {"address": "t2u", "time": "2026-12-05 13:41:00 MST", "speaker": "drayden", "text": "Okay."}]
HL = wj(T / "hl.json", {"summary": "Rename agreed; symlink kept through one backup.",
                        "highlights": [{"kind": "decision", "text": "Rename to awareness_chain.json", "addresses": ["t1u"]},
                                       {"kind": "iris_proposal", "text": "Keep the symlink through one backup", "addresses": ["t1a"]}]})

# 1 mixed-path guard: archive pointed live while chain is dry -> refuse before writing anything
CCO.ARCHIVE, saved = LIVE_ARCH, CCO.ARCHIVE
r = CCO.closeout(wl(T / "in0.jsonl", M), HL, "x")
CCO.ARCHIVE = saved
rec("mixed live/dry paths refuse, live archive not created", r["ok"] is False and "mixed" in r["reason"] and not LIVE_ARCH.exists(), r)

# 2 plan is read-only
r = CCO.plan(str(T / "in0.jsonl"))
rec("plan previews 3 and writes nothing", r["would_archive"] == 3 and not (T / "chat_archive" / "index.jsonl").exists(), r)

# 3 no highlights -> refused, nothing archived
r = CCO.closeout(str(T / "in0.jsonl"), None, rsha())
rec("highlights required (Iris decides)", r["ok"] is False and not (T / "chat_archive" / "index.jsonl").exists(), r)

# 4 real (dry) close-out
s0 = rsha()
st0 = AL.read_state()
r = CCO.closeout(str(T / "in0.jsonl"), HL, s0)
st = AL.read_state()
cc = st.get("chat_carry") or {}
ent = (cc.get("entries") or [{}])[0]
arch = [json.loads(x) for x in Path(ent.get("archive_file", "/nonexistent")).read_text().splitlines()] if ent else []
rec("close-out commits one cycle", r.get("committed") and st["cycle"] == st0["cycle"] + 1 and st["chain"] == s0, r)
rec("both sides archived word for word", [a["text"] for a in arch] == [m["text"] for m in M] and [a["speaker"] for a in arch] == ["drayden", "iris", "drayden"])
rec("entry points to exact range + sha", ent.get("first", {}).get("address") == "t1u" and ent.get("last", {}).get("address") == "t2u"
    and ent.get("archive_sha256") == hashlib.sha256(Path(ent["archive_file"]).read_bytes()).hexdigest())
rec("final exchange keeps both sides", cc["final_exchange"]["iris"]["text"] == M[1]["text"] and cc["final_exchange"]["drayden_or_other"]["text"] == "Okay.")
bm = CCO.read_bookmark()["sources"]["iris-chat"]
rec("bookmark at last carried message", bm["last_address"] == "t2u" and bm["chain_cycle"] == st["cycle"])
rec("dry epicenter written, linkage ok", Path(os.environ["EPICENTER_PATH"]).is_file() and ACC.receive()["linkage"] == "ok")

# 5 re-run with overlap: nothing imported twice; same words at a new time kept as a new moment
M2 = M + [{"address": "t3u", "time": "2026-12-05 16:00:00 MST", "speaker": "drayden", "text": "Okay."},
          {"address": "t3a", "time": "2026-12-05 16:00:20 MST", "speaker": "iris", "text": "Noted."}]
r = CCO.closeout(wl(T / "in1.jsonl", M2), HL, rsha())
st = AL.read_state()
a2 = [json.loads(x) for x in Path(st["chat_carry"]["entries"][0]["archive_file"]).read_text().splitlines()]
rec("only past-bookmark messages carried", r.get("committed") and [a["address"] for a in a2] == ["t3u", "t3a"], r)
rec("same words at another time kept", a2[0]["text"] == "Okay.")
idx = [json.loads(x)["key"] for x in (T / "chat_archive" / "index.jsonl").read_text().splitlines()]
rec("no recorded message archived twice", len(idx) == len(set(idx)) == 5)

# 6 input missing the bookmark message -> refuse (gap guard)
r = CCO.closeout(wl(T / "in2.jsonl", [{"address": "t9u", "time": "x", "speaker": "drayden", "text": "later"}]), HL, rsha())
rec("gap guard: input must include the bookmark", r["ok"] is False and "bookmark" in r["reason"], r)

# 7 live call (armed app hold) -> queued, chain untouched; call close-out first; catch-up carries it as own entry
(Path(AL.DIR) / "app_voice_hold.json").write_text(json.dumps({"status": "holding", "call_id": "cafe", "open_sha": rsha()}))
before = AL.read_state()["sha"]
M3 = M2 + [{"address": "t4u", "time": "2026-12-05 16:05:00 MST", "speaker": "drayden", "text": "typed during the call"}]
r = CCO.closeout(wl(T / "in3.jsonl", M3), HL, rsha(), trigger="close out chat")
rec("live call: queued, not committed", r["ok"] and not r["committed"] and r["archived"]["status"] == "queued_live_call"
    and AL.read_state()["sha"] == before and CCO.read_bookmark()["sources"]["iris-chat"]["last_address"] == "t3a", r)
(Path(AL.DIR) / "app_voice_hold.json").unlink()
call = ACC.commit(rsha(), "call close-out words", "call close-out reply")  # simulates the call's own close-out going first
r = CCO.closeout(str(T / "in3.jsonl"), HL, rsha(), trigger="catch-up at chat open")
e = AL.read_state()["chat_carry"]["entries"][0]
rec("catch-up after call carries queued stretch as its own entry", call["written"] and r.get("committed")
    and e["last"]["address"] == "t4u" and (e.get("ran_alongside") or {}).get("live_call"), r)

# 8 stale sha -> commit_refused, bookmark unchanged; then the right sha carries it
M4 = M3 + [{"address": "t5u", "time": "2026-12-05 16:10:00 MST", "speaker": "drayden", "text": "one more"}]
r = CCO.closeout(wl(T / "in4.jsonl", M4), HL, s0)
rec("stale sha refused, bookmark not moved", r["ok"] is False and CCO.read_bookmark()["sources"]["iris-chat"]["last_address"] == "t4u"
    and CCO.status_brief()["commit_refused"] == 1, r)
r = CCO.closeout(str(T / "in4.jsonl"), HL, rsha())
rec("retry with received sha carries the refused stretch once", r.get("committed") and CCO.status_brief()["pending"] == 0
    and CCO.read_bookmark()["sources"]["iris-chat"]["last_address"] == "t5u", r)

# 9 side stream: own source required; archived + labeled only; merge records seams as written
S = [{"address": "p1u", "time": "2026-12-05 16:02:00 MST", "speaker": "drayden", "text": "from my phone"}]
r = CCO.closeout(wl(T / "s.jsonl", S), HL, rsha(), stream="side")
rec("side stream needs its own source", r["ok"] is False, r)
before = AL.read_state()["sha"]
r = CCO.closeout(str(T / "s.jsonl"), HL, rsha(), stream="side", source="iris-chat-phone", instance="phone")
sid = (r.get("archived") or {}).get("stretch")
rec("side stream archived awaiting merge, no commit", r["ok"] and not r["committed"] and AL.read_state()["sha"] == before
    and r["archived"]["status"] == "awaiting_merge", r)
seam = [{"topic": "symlink timing", "holder": "after one backup", "side": "after two backups"}]
r = CCO.merge(sid, rsha(), wj(T / "seams.json", seam))
e = AL.read_state()["chat_carry"]["entries"][0]
rec("merge commits with seam kept verbatim", r.get("committed") and e["stream"] == "side" and e["seams"] == seam, r)

# 10 commit layer guard and auth guard
r = ACC.commit(rsha(), "x", "y", layers={"cycle": 99})
rec("commit refuses non chat_* layers", r["ok"] is False and AL.read_state()["cycle"] != 99, r)
os.environ["CURSOR_CONVERSATION_ID"] = "someone-else"
r = CCO.closeout(str(T / "in4.jsonl"), HL, "x")
os.environ["CURSOR_CONVERSATION_ID"] = IRIS
rec("other callers refused", r["ok"] is False and "not this Iris" in r["reason"], r)

live_after = hashlib.sha256(LIVE_PACKET.read_bytes()).hexdigest()
rec("live chain file untouched by the test", live_before == live_after)
rec("live archive never created", not LIVE_ARCH.exists())
print(f"\n{len(PASSES)} passed, {len(FAILS)} failed; temp dir {T}")
sys.exit(1 if FAILS else 0)
