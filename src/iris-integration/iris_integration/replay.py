"""F28 replay guards, with F27 (replay only the cut-off turn) and F29 (go back one turn), Iris side.

Reuses base_agent_beta.conduct.Conduct by import, unchanged: guard 1 stamps every spoken turn with
a sequence number at its start, guard 2 freezes that number on a cut-off (120 s buffer), guard 3
replays the frozen number verbatim, once, and refuses anything else instead of guessing.

Iris additions:
  - Drayden's own retrieval phrasing counts as a replay request ("can you retrieve it", "you lost
    audio", "reconstruct what you just said"), from call 592b9474 at 11:12:18 and 11:18:47.
  - "Back on track" / "continue where you left off" asks for the conversational thread, so the
    frozen turn wins over the latest thing said (TT-L06, 11:21:56).
  - A replay text check: before speaking a replay, `check_replay_text` compares it with the
    frozen turn and refuses it if it matches an earlier turn better (the 11:18:53 miss).

`audit_recorded` is the read-only adapter that runs a recorded call log through the guards.
"""
from ._base import base_conduct, overlap
from .hold import IRIS_CFG, has_marker

RETRIEVE = IRIS_CFG["replay"]["request_markers"] + ["where you left off", "back on track",
                                                    "going back to what you were saying"]


class IrisReplay:
    def __init__(self, store, clock, cfg: dict | None = None, log_name: str = "logs/iris_replay.jsonl"):
        self.c = base_conduct.Conduct(store, clock, base_conduct._merge(IRIS_CFG, cfg or {}), log_name=log_name)
        self.log = self.c.log

    def user_turn(self, text: str) -> int:
        return self.c.user_turn(text)

    def begin_user_turn(self, text: str = "") -> int:
        return self.c.begin_user_turn(text)

    def end_user_turn(self, seq: int, text: str) -> None:
        self.c.end_user_turn(seq, text)

    def agent_turn(self, text: str) -> int:
        return self.c.agent_turn(text)

    def begin_agent_turn(self, text: str) -> int:
        return self.c.begin_agent_turn(text)

    def end_agent_turn(self, seq: int) -> None:
        self.c.end_agent_turn(seq)

    def cut_off(self, by: str = "audio", seq: int | None = None):
        return self.c.cut_off(by, seq)

    def is_request(self, text: str) -> bool:
        return has_marker(text, RETRIEVE)

    def replay(self, seq: int | None = None) -> dict:
        return self.c.replay(seq)

    def check_replay_text(self, frozen_seq: int, reply: str, min_match: float = 0.5) -> dict:
        """Refuse a replay whose words match another turn better than the frozen one."""
        turns = {t.seq: t for t in self.c.context_turns()}
        target = turns.get(frozen_seq)
        if target is None:
            return {"ok": False, "reason": f"no turn {frozen_seq}"}
        to_frozen = overlap(target.text, reply)
        others = [(overlap(t.text, reply), s) for s, t in turns.items()
                  if s != frozen_seq and t.speaker == "agent" and t.replay_of is None and t.text != reply]
        best = max(others, default=(0.0, None))
        if to_frozen >= min_match or best[0] <= to_frozen:
            self.log.append("replay_text_ok", "replay matches the frozen turn", spoken_seq=frozen_seq,
                            match=to_frozen)
            return {"ok": True, "match_frozen": to_frozen}
        self.log.append("replay_text_refused", "replay matches an earlier turn better than the frozen one; "
                        "not speaking it", spoken_seq=frozen_seq, match_frozen=to_frozen,
                        better_seq=best[1], match_better=best[0])
        return {"ok": False, "match_frozen": to_frozen, "better_seq": best[1], "match_better": best[0],
                "reason": f"matches turn {best[1]} ({best[0]}) better than frozen turn {frozen_seq} ({to_frozen})"}


def _truncated(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and t[-1] not in ".!?\"'”)"


def audit_recorded(turns: list[dict], buffer_s: float = 120.0, min_match: float = 0.5) -> dict:
    """Read-only. Walks a recorded log in order, stamps a sequence number on every turn (guard 1),
    freezes an agent turn that ends mid-sentence (guard 2: an audio cut), and at each retrieval
    request checks the agent's next turn against the frozen number (guard 3)."""
    seq, frozen, out = 0, None, []
    ordered = sorted(turns, key=lambda t: t["start"])
    stamped = []
    for t in ordered:
        seq += 1
        stamped.append({**t, "seq": seq})
    used = set()
    for i, t in enumerate(stamped):
        if t["speaker"] == "agent" and "update" not in (t.get("tags") or []) and _truncated(t["text"]):
            frozen = t                                           # guard 2: freeze at the cut
        if t["speaker"] != "user" or not has_marker(t["text"], RETRIEVE):
            continue
        nxt = next((a for a in stamped[i + 1:] if a["speaker"] == "agent"
                    and "update" not in (a.get("tags") or [])), None)
        if nxt is None:
            continue
        if any(o["reply_seq"] == nxt["seq"] for o in out):
            continue                                             # several asks, one reply
        row = {"request_clock": t.get("clock"), "request": t["text"][:80], "reply_seq": nxt["seq"],
               "reply_clock": nxt.get("clock"), "reply": nxt["text"][:80]}
        if frozen is None or (t["start"] - frozen["end"]) > buffer_s:
            row.update(verdict="no_frozen_turn", note="nothing frozen inside the buffer; the guard refuses "
                       "to guess from position" + ("; a 'back on track' ask goes to thread return "
                       "(iris_integration.threads)" if has_marker(t["text"], ["back on track", "where you left off",
                       "broke context"]) else ""))
        elif frozen["seq"] in used:
            row.update(verdict="duplicate_refused", frozen_seq=frozen["seq"])
        else:
            m_frozen = overlap(frozen["text"], nxt["text"])
            prior_agents = [a for a in stamped[:i] if a["speaker"] == "agent" and a["seq"] != frozen["seq"]]
            best = max(((overlap(a["text"], nxt["text"]), a) for a in prior_agents), key=lambda x: x[0],
                       default=(0.0, None))
            row.update(frozen_seq=frozen["seq"], frozen_clock=frozen.get("clock"), frozen_text=frozen["text"][:80],
                       match_frozen=m_frozen)
            if m_frozen >= min_match or (best[0] <= m_frozen and m_frozen > 0):
                row["verdict"] = "replayed_frozen_turn"
            elif best[0] < min_match:
                row.update(verdict="unclear", note="the next reply matches neither the frozen turn nor an "
                           "earlier one; not counted as a replay either way")
            else:
                row.update(verdict="wrong_turn_replayed", replayed_seq=best[1]["seq"],
                           replayed_clock=best[1].get("clock"), match_replayed=best[0],
                           note="guard 3 would have refused this text and replayed the frozen turn")
            used.add(frozen["seq"])
        out.append(row)
    return {"adapter": "iris_integration.replay.audit_recorded (read-only)", "turns_stamped": seq,
            "requests": len(out), "wrong_turn": sum(r["verdict"] == "wrong_turn_replayed" for r in out),
            "correct": sum(r["verdict"] == "replayed_frozen_turn" for r in out),
            "unclear": sum(r["verdict"] == "unclear" for r in out),
            "no_frozen_turn": sum(r["verdict"] == "no_frozen_turn" for r in out), "rows": out,
            "limits": "Cut-offs are inferred from agent text that ends mid-sentence; a cut that the bot track "
                      "lost entirely (e.g. 'Quick aside...' at about 11:21:50, mic track only) is not visible."}
