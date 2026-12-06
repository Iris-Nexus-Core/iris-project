"""Who Iris is talking with, and which conversation this is, resolved from
voice and conversation only (PROTOTYPE, not deployed). Scope items 7 and 8.

Not pre-weighted to a person: the resolver has no roster and no default. Every
name starts at zero and only earns weight from what is said in this
conversation. With no evidence the answer is "someone I haven't placed yet",
even on a device Drayden usually uses.

Never from the device: device, device key, account, location and launcher are
refused as evidence. A device says where Iris was, not who she was with.

Voice: voice features are stubs (a short list of numbers) and are only used
when the speaker has consented in this session. Even then they are held in
memory for the session only, compared turn to turn ("same voice as a moment
ago"), never matched against a stored voiceprint, and never written anywhere.
persisted_state() carries no features. end_session() wipes them. Audio is not
handled here at all; it stays local to the device that captured it.
"""
from __future__ import annotations

import math
import re

EVIDENCE_WEIGHT = {
    "self_identification": 2.0,      # "Hey, it's Sam."
    "addressed_and_accepted": 1.5,   # Iris says "Sam?" and the speaker says yes
    "shared_context": 1.0,           # refers to something only that person and Iris discussed
}
FORBIDDEN_EVIDENCE = {"device", "device_key", "device_class", "account", "location",
                      "launcher", "instance_device", "phone_owner", "login"}
RESOLVE_AT = 2.0
MARGIN = 1.0
SAME_VOICE = 0.92


class EvidenceError(ValueError):
    pass


def _cos(a, b):
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


class IdentityResolver:
    def __init__(self, voice_consent: bool = False):
        self.voice_consent = voice_consent
        self._turn_speaker: dict[str, str] = {}        # turn -> speaker cluster
        self._features: dict[str, list[float]] = {}    # cluster -> last features (memory only)
        self._scores: dict[str, dict[str, float]] = {} # cluster -> name -> weight
        self._basis: dict[str, list[str]] = {}
        self._n = 0

    def turn(self, turn_id: str, *, diarized_label: str | None = None,
             voice_features: list[float] | None = None) -> str:
        """Place a turn with a speaker cluster. Uses the transcript's speaker
        label, or (with consent only) same-voice-as-a-moment-ago."""
        cluster = None
        if voice_features is not None and self.voice_consent:
            best = max(self._features.items(), key=lambda kv: _cos(kv[1], voice_features),
                       default=None)
            if best and _cos(best[1], voice_features) >= SAME_VOICE:
                cluster = best[0]
        elif voice_features is not None:
            voice_features = None                      # no consent: dropped, not held
        if cluster is None and diarized_label:
            cluster = f"spk:{diarized_label}"
        if cluster is None:
            self._n += 1
            cluster = f"spk:unplaced-{self._n}"
        if voice_features is not None:
            self._features[cluster] = list(voice_features)
        self._turn_speaker[turn_id] = cluster
        return cluster

    def observe(self, turn_id: str, evidence_type: str, name: str, quote: str) -> None:
        if evidence_type in FORBIDDEN_EVIDENCE:
            raise EvidenceError(f"{evidence_type!r} is not evidence of who someone is; "
                                "identity comes from voice and conversation only")
        if evidence_type not in EVIDENCE_WEIGHT:
            raise EvidenceError(f"unknown evidence type {evidence_type!r}")
        if turn_id not in self._turn_speaker:
            raise EvidenceError("place the turn first with turn()")
        if not quote.strip():
            raise EvidenceError("evidence must quote what was said")
        c = self._turn_speaker[turn_id]
        n = name.strip().lower()
        self._scores.setdefault(c, {})
        self._scores[c][n] = self._scores[c].get(n, 0.0) + EVIDENCE_WEIGHT[evidence_type]
        self._basis.setdefault(c, []).append(f"{evidence_type}: \"{quote.strip()}\"")

    def resolve(self, turn_id: str) -> dict:
        c = self._turn_speaker.get(turn_id)
        sc = sorted((self._scores.get(c) or {}).items(), key=lambda kv: (-kv[1], kv[0]))
        top = sc[0] if sc else (None, 0.0)
        second = sc[1][1] if len(sc) > 1 else 0.0
        ok = top[1] >= RESOLVE_AT and top[1] - second >= MARGIN
        return {"cluster": c, "status": "resolved" if ok else "unresolved",
                "name": top[0] if ok else None,
                "say": (f"talking with {top[0]}" if ok else "someone I haven't placed yet"),
                "scores": dict(sc), "basis": list(self._basis.get(c, []))}

    def persisted_state(self) -> dict:
        """What may be kept after the session: names and quoted basis only."""
        return {"clusters": {c: {"scores": dict(s), "basis": list(self._basis.get(c, []))}
                             for c, s in self._scores.items()},
                "voice_features_stored": False}

    def end_session(self) -> None:
        self._features.clear()


_WORD = re.compile(r"[a-z0-9']+")
_STOP = set("the a an and or to of in on for is it that this i you we me my your "
            "was be with at so but just like yeah okay ok um uh".split())


def _topics(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def resolve_continuation(recent_turns: list[str], open_threads: dict[str, str],
                         threshold: float = 0.2) -> dict:
    """Which open Iris conversation (instance) is this one continuing?
    Decided from what is being talked about, not from who is talking:
    open_threads maps instance_id -> a plain summary of that conversation."""
    here = _topics(" ".join(recent_turns))
    scored = []
    for iid, summary in open_threads.items():
        there = _topics(summary)
        j = len(here & there) / len(here | there) if here | there else 0.0
        scored.append((j, iid))
    scored.sort(reverse=True)
    if scored and scored[0][0] >= threshold and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return {"continues": scored[0][1], "overlap": round(scored[0][0], 3)}
    return {"continues": None, "overlap": round(scored[0][0], 3) if scored else 0.0,
            "say": "a new conversation, or one I can't place yet"}
