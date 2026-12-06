"""Build the offline replay set (20 turns from closed calls). Read-only on every source."""
import json, sys
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from context_packager import levers as LV
from context_cortex import cortex as C

ST = Path("/workspace/iris/jobs/rolling-follower/state")
HOT = Path("/workspace/iris/ai-memory/hot")
PICK = {"71ad9f5e": [0, 5, 11, 14, 17], "7d6e45f6": [2, 4, 9],
        "488d4e67": [0, 3, 6, 9, 12, 14, 16, 22, 24, 28, 32, 40]}
WWA = {"71ad9f5e": "where_we_are.md.backup-2026-11-27-2050-pre-tonight",   # written 20:46, before 8:51 PM start
       "7d6e45f6": "where_we_are.md.backup-2026-11-27-2050-pre-tonight",   # 21:12 copy is partial; keep pre-call
       "488d4e67": "where_we_are.md.backup-2026-11-27-2305-pre-refresh"}   # written 21:12, before 9:38 PM start
LATER = {"71ad9f5e": ["71ad9f5e", "7d6e45f6", "488d4e67"], "7d6e45f6": ["7d6e45f6", "488d4e67"],
         "488d4e67": ["488d4e67"]}
PREV = {"71ad9f5e": Path("/workspace/iris/jobs/efficiency-update/rolling-test/e478032b_sofar.turns.jsonl"),
        "7d6e45f6": ST / "71ad9f5e.turns.jsonl", "488d4e67": ST / "7d6e45f6.turns.jsonl"}


def rows(p):
    return [json.loads(l) for l in open(p)]


def recent_text(prev_path, prev_id):
    r = rows(prev_path)[-6:]
    lines = ["# RECENT VERBATIM (replay reconstruction)", f"## Last 6 turns of call {prev_id}"]
    lines += [f"{x['stamp']} {x['speaker']}: {x['text'][:600]} <{prev_id}>" for x in r]
    return "\n".join(lines)


def epicenter_text(call, rr, i):
    prior = rr[max(0, i - 6):i]
    out = [f"# EPICENTER (replay, call {call}, entries before the ask)"]
    for k, x in enumerate(prior, max(0, i - 6) + 1):
        out.append(f"E{call}-{k:02d} {x['speaker']} {x['stamp']} \"{x['text'][:500]}\"" if x['speaker'] == 'Drayden'
                   else f"E{call}-{k:02d} {x['speaker']} {x['stamp']} spoken: {x['text'][:500]}")
    return "\n".join(out)


def build():
    base = LV.load_sources()
    pinned_lines = (HOT / "pinned.md.prev").read_text().splitlines()
    turns = []
    for call, idxs in PICK.items():
        rr = rows(ST / f"{call}.turns.jsonl")
        prev_id = PREV[call].name.split("_")[0].split(".")[0]
        later = LATER[call]
        pinned = "\n".join(l for l in pinned_lines if not any(f"<{c}" in l for c in later))  # no lines from this or later calls
        for i in idxs:
            src = dict(base)
            src["pinned"] = pinned
            src["where_we_are"] = (HOT / WWA[call]).read_text(errors="replace").strip()
            src["recent_turns"] = recent_text(PREV[call], prev_id)
            src["epicenter"] = epicenter_text(call, rr, i)
            turns.append({"key": f"{call}#{i}", "call": call, "i": i, "ask": rr[i]["text"],
                          "reply": rr[i + 1]["text"], "sources": src})
    return turns


if __name__ == "__main__":
    T = build()
    out = []
    for t in T:
        pool = C.build_pool(t["sources"])
        out.append({"key": t["key"], "ask": t["ask"], "reply": t["reply"],
                    "pool": [[l.id, l.source, l.text[:260]] for l in pool]})
    (HERE / "shadow_logs" / "replay_pool_for_labeling.json").write_text(json.dumps(out, indent=1))
    print(len(T), [len(o["pool"]) for o in out])
