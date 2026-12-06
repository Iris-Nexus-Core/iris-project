"""Interrupt pattern control - pure logic, OFFLINE ONLY (Phase A).

Not wired into any live loop: Stage 8 live-loop timing is parked by Drayden.

decide_yield() answers one question when the user starts speaking while Iris
is talking: stop now, finish the current clause, or finish the current thought.
"""
from __future__ import annotations

from dataclasses import dataclass

YIELD_NOW = "yield_now"
FINISH_CLAUSE = "finish_clause"
FINISH_THOUGHT = "finish_thought"


@dataclass
class YieldInput:
    user_speech_onset: bool        # VAD says the user started speaking
    user_speech_ms: int            # how long the user has been speaking so far
    words_left_in_clause: int      # Iris's position: words until the next clause boundary
    words_left_in_thought: int     # words until the end of the current thought/sentence group
    importance: float              # 0..1, how much the rest of this thought matters (safety/fact = high)
    user_urgent: bool = False      # e.g. "stop", "wait", "Iris" detected in partial ASR


def decide_yield(x: YieldInput, *, sustained_ms: int = 350, short_clause_words: int = 4,
                 short_thought_words: int = 8, high_importance: float = 0.8) -> str | None:
    """Return None (keep talking, no interruption), or one of the three decisions.

    Rules, in order:
      1. no onset -> None.
      2. explicit urgent cue -> yield now.
      3. user speech under `sustained_ms` is treated as a backchannel ("mm-hm"):
         keep going unless the clause is about to end anyway -> None.
      4. high-importance content (safety, a hard fact mid-statement) with a short
         remaining thought -> finish the thought.
      5. a clause ending within `short_clause_words` -> finish the clause.
      6. otherwise -> yield now (Drayden's floor wins by default).
    """
    if not x.user_speech_onset:
        return None
    if x.user_urgent:
        return YIELD_NOW
    if x.user_speech_ms < sustained_ms:
        return None
    imp = max(0.0, min(1.0, x.importance))
    if imp >= high_importance and x.words_left_in_thought <= short_thought_words:
        return FINISH_THOUGHT
    if x.words_left_in_clause <= short_clause_words:
        return FINISH_CLAUSE
    return YIELD_NOW
