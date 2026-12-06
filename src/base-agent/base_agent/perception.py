"""Perceptive window and context building.

PROTECTED INVARIANT: the full text of every prior reply the agent has given in
the session stays in the context it reasons over. No variant may strip, trim,
summarize or paraphrase the agent's own replies. Other material (the compact
state map, relationship map) may be compact; the agent's own words may not.

Every context builder is registered in VARIANTS. The test suite checks every
registered variant, so a new variant that strips replies fails the tests.
"""
from .errors import ProtectedInvariantError


class PerceptiveWindow:
    def __init__(self):
        self._turns: list[tuple[str, str, str]] = []  # (turn_id, speaker, text)

    def add(self, turn_id: str, speaker: str, text: str) -> None:
        self._turns.append((turn_id, speaker, text))

    @property
    def own_replies(self) -> list[str]:
        return [t for _, s, t in self._turns if s == "agent"]

    @property
    def turns(self) -> list[tuple[str, str, str]]:
        return list(self._turns)


def _render_turns(window: PerceptiveWindow) -> str:
    return "\n".join(f"[{tid}] {spk}: {txt}" for tid, spk, txt in window.turns)


def build_base(window, state_map: str, relationship_map: str, current: dict) -> str:
    parts = [
        "## State map (goals, open threads, decisions)", state_map or "(empty)",
        "## Relationship map", relationship_map or "(empty)",
        "## Session so far (own replies in full)", _render_turns(window) or "(none)",
        "## Current turn", f"{current['speaker']}: {current['text']}",
        f"clip_ref: {current.get('clip_ref')}",
    ]
    return "\n".join(parts)


def build_pilot_android(window, state_map, relationship_map, current) -> str:
    # Phone variant: same structure; the device has no live audio analysis, so
    # only the clip reference travels. Own replies are still carried in full.
    return build_base(window, state_map, relationship_map, current)


def build_pc_lineage(window, state_map, relationship_map, current) -> str:
    # Placeholder for the PC build: persistent memory and a tighter perception
    # loop layer ON TOP of the base context; they add, never remove.
    return build_base(window, state_map, relationship_map, current) + "\n## PC layers\n(TODO: persistent memory, perception loop)"


VARIANTS = {
    "base": build_base,
    "pilot_android": build_pilot_android,
    "pc_lineage": build_pc_lineage,
}


def assert_window_intact(context: str, window: PerceptiveWindow) -> None:
    for reply in window.own_replies:
        if reply not in context:
            raise ProtectedInvariantError(
                "Perceptive window invariant broken: an own prior reply is missing "
                "or altered in the context.")


PINNED_HEADER = "## Pinned interruption layer (front of awareness)"
PINNED_MAX_BYTES = 6144


def build_context_with_pinned(variant: str, window, state_map, relationship_map,
                              current, pinned: str | None) -> str:
    """Item 3 (layered context for interruption recovery, built 2026-11-16).

    Puts a pinned interruption layer at the FRONT of the context, ahead of the
    normal variant output. It only adds: the variant's own context, with every
    own prior reply in full, follows unchanged, and the perceptive-window
    invariant is enforced on the result. An oversized layer is refused rather
    than allowed to crowd the window.
    """
    ctx = build_context(variant, window, state_map, relationship_map, current)
    if not pinned or not pinned.strip():
        return ctx
    if len(pinned.encode("utf-8")) > PINNED_MAX_BYTES:
        raise ValueError(f"pinned layer exceeds {PINNED_MAX_BYTES} bytes")
    full = f"{PINNED_HEADER}\n{pinned.strip()}\n\n{ctx}"
    assert_window_intact(full, window)
    if not full.endswith(ctx):
        raise ProtectedInvariantError("Pinned layer altered the base context.")
    return full


def build_context(variant: str, window, state_map, relationship_map, current) -> str:
    if variant not in VARIANTS:
        raise KeyError(f"unknown variant {variant!r}")
    ctx = VARIANTS[variant](window, state_map, relationship_map, current)
    assert_window_intact(ctx, window)  # enforced at runtime, not only in tests
    return ctx
