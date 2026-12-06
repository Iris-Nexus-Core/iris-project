"""Allow list for actions. Deny by default.

An action runs only if its action type is listed and its target matches one of
the listed targets ("*" matches any target). Anything missing is denied.
"""
import json
from pathlib import Path

from .errors import ActionDenied


class AllowList:
    def __init__(self, allow: dict | None = None):
        self._allow = {k: set(v) for k, v in (allow or {}).items()}

    @classmethod
    def from_file(cls, path) -> "AllowList":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data.get("allow", {}))

    def permits(self, action_type: str, target: str) -> bool:
        targets = self._allow.get(action_type)
        if not targets:
            return False
        return "*" in targets or target in targets

    def require(self, action_type: str, target: str) -> None:
        if not self.permits(action_type, target):
            raise ActionDenied(f"{action_type}:{target} is not on the allow list")
