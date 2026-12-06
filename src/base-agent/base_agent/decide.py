"""Decide: one model call with a strict output schema.

The model must return a JSON object with exactly three keys:
  action_type (string), target (string), payload (object).
Anything else is rejected. The model backend is an interface; V1 ships only an
offline rule backend for tests. No model provider is wired in.
"""
import json
from dataclasses import dataclass

from .errors import SchemaError

SCHEMA_KEYS = {"action_type", "target", "payload"}


@dataclass(frozen=True)
class Decision:
    action_type: str
    target: str
    payload: dict


def parse_decision(raw: str) -> Decision:
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SchemaError(f"decision is not JSON: {e}") from None
    if not isinstance(obj, dict) or set(obj) != SCHEMA_KEYS:
        raise SchemaError(f"decision keys must be exactly {sorted(SCHEMA_KEYS)}")
    if not isinstance(obj["action_type"], str) or not obj["action_type"]:
        raise SchemaError("action_type must be a non-empty string")
    if not isinstance(obj["target"], str):
        raise SchemaError("target must be a string")
    if not isinstance(obj["payload"], dict):
        raise SchemaError("payload must be an object")
    return Decision(obj["action_type"], obj["target"], obj["payload"])


class ModelBackend:
    """Interface. complete() receives the full context and returns raw JSON text."""

    def complete(self, context: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class OfflineRuleBackend(ModelBackend):
    """Deterministic stand-in for tests and dry runs. Makes no network call."""

    def complete(self, context: str) -> str:
        current = context.rsplit("## Current turn", 1)[-1].lower()
        if any(k in current for k in ("any updates", "status", "what's pending", "updates?")):
            return json.dumps({"action_type": "deliver_updates", "target": "user", "payload": {}})
        if "tool:" in current:
            name = current.split("tool:", 1)[1].split()[0].strip(".,")
            return json.dumps({"action_type": "tool", "target": name, "payload": {"request": current.strip()}})
        return json.dumps({"action_type": "reply", "target": "user",
                           "payload": {"text": "Understood. Noted."}})
