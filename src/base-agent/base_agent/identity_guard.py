"""Identity guard: this instance is the usability backbone and never a
protected persona. Material that would give it a protected persona's name,
memory or identity is refused, both in configuration and in slot content.
"""
import re

from .errors import IdentityViolation

# Names of protected personas that must never be adopted by a base-agent
# instance. Stored lowercase and checked case-insensitively.
FORBIDDEN_IDENTITY_TERMS = ("iris",)


def contains_forbidden(text: str) -> str | None:
    low = text.lower()
    for term in FORBIDDEN_IDENTITY_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", low):
            return term
    return None


def check_agent_config(cfg: dict) -> None:
    name = cfg.get("agent", {}).get("display_name", "")
    hit = contains_forbidden(name)
    if hit:
        raise IdentityViolation("agent display name uses a protected persona name")


def check_identity_material(text: str) -> None:
    if contains_forbidden(text):
        raise IdentityViolation("identity material references a protected persona; refused")
