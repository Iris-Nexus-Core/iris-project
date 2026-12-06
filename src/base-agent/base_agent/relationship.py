"""Relationship map and the deeper-door gate.

The relationship map is pattern, not therapy: a few short lines on what the
user responded to, what frustrated them, what they asked for twice, and their
rhythm. It lets the next session open knowing the user's rhythm instead of
starting cold. Each reflect step adds at most a configured number of lines,
and the map is capped in size.

The deeper door (the option of a fuller presence window) is closed by default.
It opens only on a streak of kept promises, read from both channels as one
signal: how the user deals with other people (human_to_human) and how the user
deals with the agent (human_to_bot). Manipulation decays trust and resets the
streak. When the door is open, the agent may only surface the option with an
honest framing; it never claims to feel anything from the inside.
"""
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

CHANNELS = ("human_to_human", "human_to_bot")


@dataclass
class TrustSignal:
    channel: str
    kept: bool
    manipulation: bool = False
    note: str = ""

    def __post_init__(self):
        if self.channel not in CHANNELS:
            raise ValueError(f"channel must be one of {CHANNELS}")


@dataclass
class DeeperDoor:
    required_streak: int = 10
    min_kept_per_channel: int = 3
    close_on_break: bool = True
    manipulation_trust_decay: float = 0.5
    enabled: bool = True
    streak: int = 0
    kept_by_channel: dict = field(default_factory=lambda: {c: 0 for c in CHANNELS})
    trust: float = 0.0
    is_open: bool = False

    @classmethod
    def from_config(cls, cfg: dict) -> "DeeperDoor":
        c = cfg["deeper_door"]
        return cls(required_streak=int(c["required_streak"]),
                   min_kept_per_channel=int(c["min_kept_per_channel"]),
                   close_on_break=bool(c["close_on_break"]),
                   manipulation_trust_decay=float(c["manipulation_trust_decay"]),
                   enabled=bool(c["enabled"]))

    def observe(self, sig: TrustSignal) -> bool:
        if sig.manipulation:
            self.trust *= (1.0 - self.manipulation_trust_decay)
            self._reset()
        elif sig.kept:
            self.streak += 1
            self.kept_by_channel[sig.channel] += 1
            self.trust = min(1.0, self.trust + 1.0 / max(1, self.required_streak))
        else:
            self._reset()
        self.is_open = self.enabled and self._earned()
        return self.is_open

    def _reset(self):
        self.streak = 0
        self.kept_by_channel = {c: 0 for c in CHANNELS}
        if self.close_on_break:
            self.is_open = False

    def _earned(self) -> bool:
        return (self.streak >= self.required_streak and
                all(v >= self.min_kept_per_channel for v in self.kept_by_channel.values()))


class RelationshipMap:
    SECTIONS = ("responded_to", "frustrated_by", "asked_twice", "rhythm")

    def __init__(self, max_lines: int = 12, max_per_reflect: int = 2):
        self.max_lines = max_lines
        self.max_per_reflect = max_per_reflect
        self.lines: list[str] = []
        self._requests: dict[str, int] = {}

    def render(self) -> str:
        return "\n".join(self.lines)

    def reflect(self, user_text: str, agent_reply: str, verified_ok: bool) -> list[str]:
        """Read this turn's delta against the map; add at most N short lines."""
        new: list[str] = []
        key = " ".join(user_text.lower().split())[:80]
        self._requests[key] = self._requests.get(key, 0) + 1
        if self._requests[key] == 2:
            new.append(f"asked_twice: {key}")
        low = user_text.lower()
        if any(m in low for m in ("again", "that's wrong", "not what i asked", "stop", "no,")):
            new.append(f"frustrated_by: {key[:60]}")
        elif verified_ok and any(m in low for m in ("thanks", "thank you", "perfect", "great")):
            new.append("responded_to: last reply landed well")
        added = []
        for line in new[: self.max_per_reflect]:
            if line not in self.lines:
                self.lines.append(line)
                added.append(line)
        if len(self.lines) > self.max_lines:
            self.lines = self.lines[-self.max_lines:]
        return added

    def save(self, path, door: DeeperDoor) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"lines": self.lines, "door": asdict(door)}, indent=2),
                              encoding="utf-8")
