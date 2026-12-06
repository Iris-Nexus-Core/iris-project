"""Core loop: ingest -> decide -> act -> verify -> reflect -> record.

ingest   Take the user's turn (text plus clip reference) into the perceptive window.
decide   One model call over the full context, with a strict output schema.
act      Run the decided action only if it is on the allow list.
verify   Check the result against what was asked before anything is reported.
reflect  Update the compact relationship map and the deeper-door gate.
record   Append the turn to the turn log and a one-line delta to durable memory.
"""
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .allowlist import AllowList
from .clock import Clock
from .config import ROOT, load_config
from .datapath import Turn
from .decide import Decision, ModelBackend, OfflineRuleBackend, parse_decision
from .errors import ActionDenied, SchemaError
from .identity_guard import check_agent_config
from .logs import AppendOnlyLog, EventLog, TurnLog
from .perception import PerceptiveWindow, build_context
from .relationship import DeeperDoor, RelationshipMap, TrustSignal
from .tools import ToolResult, registry
from .traits import StallRule, UpdateQueue, within_reply_length


@dataclass
class StateMap:
    goals: list = field(default_factory=list)
    open_threads: list = field(default_factory=list)
    decisions: list = field(default_factory=list)

    def render(self) -> str:
        return "\n".join(f"{k}: {'; '.join(v) if v else '-'}" for k, v in asdict(self).items())


@dataclass
class Outcome:
    turn_id: str
    decision: dict
    reply: str
    verified: bool
    verify_note: str
    reflect_added: list
    door_open: bool


class Agent:
    def __init__(self, cfg: dict | None = None, backend: ModelBackend | None = None,
                 log_dir=None, clock: Clock | None = None):
        self.cfg = cfg or load_config()
        check_agent_config(self.cfg)
        self.clock = clock or Clock(self.cfg["agent"].get("timezone", "UTC"))
        self.backend = backend or OfflineRuleBackend()
        self.variant = self.cfg["agent"]["variant"]
        al_path = Path(self.cfg["allowlist_file"])
        self.allow = AllowList.from_file(al_path if al_path.is_absolute() else ROOT / al_path)
        lc = self.cfg["logging"]
        d = Path(log_dir or lc["dir"])
        d = d if d.is_absolute() else ROOT / d
        self.turn_log = TurnLog(d / lc["turn_log"], self.clock)
        self.events = EventLog(d / lc["event_log"], self.clock)
        self.memory = AppendOnlyLog(d / lc["memory_log"], self.clock)
        self.map_path = d / lc["relationship_map"]
        self.window = PerceptiveWindow()
        self.state = StateMap()
        r = self.cfg["relationship"]
        self.rel = RelationshipMap(r["max_map_lines"], r["max_lines_per_reflect"])
        self.door = DeeperDoor.from_config(self.cfg)
        self.updates = UpdateQueue(self.cfg)
        self.stalls = StallRule(self.cfg)
        self.tools = registry()

    # ---- steps -------------------------------------------------------------
    def ingest(self, turn: Turn) -> dict:
        payload = turn.live_payload()
        self.window.add(turn.turn_id, "user", turn.text)
        return payload

    def decide(self, payload: dict) -> Decision:
        # Context is built from the window as it stood before this turn, plus
        # the current turn, so the current text is not duplicated.
        prior = PerceptiveWindow()
        for tid, spk, txt in self.window.turns[:-1]:
            prior.add(tid, spk, txt)
        ctx = build_context(self.variant, prior, self.state.render(), self.rel.render(), payload)
        return parse_decision(self.backend.complete(ctx))

    def act(self, d: Decision) -> ToolResult:
        try:
            self.allow.require(d.action_type, d.target)
        except ActionDenied as e:
            self.events.event("denied", str(e), "minor", action=d.action_type, target=d.target)
            return ToolResult("error", {}, f"denied: {e}")
        if d.action_type == "reply":
            return ToolResult("ok", {"text": str(d.payload.get("text", ""))})
        if d.action_type == "deliver_updates":
            items = self.updates.deliver_on_request()
            text = " ".join(u.text for u in items) if items else "Nothing pending."
            return ToolResult("ok", {"text": text, "count": len(items)})
        if d.action_type == "queue_update":
            self.updates.push(str(d.payload.get("text", "")), d.payload.get("priority", "on_request"))
            return ToolResult("ok", {"text": "Queued."})
        if d.action_type == "tool":
            tool = self.tools.get(d.target)
            if tool is None:
                return ToolResult("error", {}, f"no tool named {d.target!r}")
            return tool.run(d.payload)
        return ToolResult("error", {}, f"no handler for {d.action_type!r}")

    def verify(self, d: Decision, res: ToolResult) -> tuple[bool, str]:
        if res.status == "stub":
            return False, f"stub: {res.note}"
        if res.status != "ok":
            return False, res.note or "action failed"
        text = res.data.get("text", "")
        if d.action_type in ("reply", "deliver_updates") and not text.strip():
            return False, "empty reply"
        if text and not within_reply_length(text, self.cfg):
            self.events.event("miss", "reply exceeded soft length limit", "minor")
            return True, "ok (over soft length)"
        return True, "ok"

    def reflect(self, user_text: str, reply: str, ok: bool,
                signals: list[TrustSignal] | None) -> list[str]:
        added = self.rel.reflect(user_text, reply, ok)
        for s in signals or []:
            self.door.observe(s)
        return added

    def record(self, turn: Turn, d: Decision, reply: str, ok: bool, note: str, added: list):
        self.turn_log.append({"turn_id": turn.turn_id, "variant": self.variant,
                              "inbound": turn.live_payload(),
                              "decision": asdict(d), "reply": reply,
                              "verified": ok, "verify_note": note})
        delta = f"{turn.turn_id}: {d.action_type}->{d.target} verified={ok}"
        if added:
            delta += " | map+" + " / ".join(added)
        self.memory.append({"delta": delta})
        self.rel.save(self.map_path, self.door)

    # ---- one full turn -----------------------------------------------------
    def handle(self, turn: Turn, signals: list[TrustSignal] | None = None) -> Outcome:
        payload = self.ingest(turn)
        try:
            d = self.decide(payload)
        except SchemaError as e:
            self.events.event("fault", f"decision schema error: {e}", "major")
            d = Decision("stall_statement", "user", {})
            stmt = self.stalls.compose(f"schema-{turn.turn_id}",
                                       "I could not form a valid next step for that turn",
                                       ["logged the fault for review"],
                                       "send it again or rephrase, and I will answer in context",
                                       cause="decision output failed the schema check",
                                       cause_evidence=str(e))
            res = ToolResult("ok", {"text": stmt or ""})
        else:
            res = self.act(d)
        ok, note = self.verify(d, res)
        reply = res.data.get("text", "") if ok else self._honest_failure(note)
        self.window.add(f"{turn.turn_id}-r", "agent", reply)
        added = self.reflect(turn.text, reply, ok, signals)
        self.record(turn, d, reply, ok, note, added)
        return Outcome(turn.turn_id, asdict(d), reply, ok, note, added, self.door.is_open)

    def _honest_failure(self, note: str) -> str:
        return f"That did not complete: {note}."

    # ---- stall and deeper door ---------------------------------------------
    def stall(self, stall_id: str, state: str, actions: list[str], standby: str,
              cause: str | None = None, evidence: str | None = None) -> str | None:
        msg = self.stalls.compose(stall_id, state, actions, standby, cause, evidence)
        if msg:
            self.events.event("stall", msg, "major", stall_id=stall_id)
            self.window.add(f"stall-{stall_id}", "agent", msg)
        return msg

    def deeper_door_offer(self) -> str | None:
        if not self.door.is_open:
            return None
        return self.cfg["deeper_door"]["honesty_framing"]
