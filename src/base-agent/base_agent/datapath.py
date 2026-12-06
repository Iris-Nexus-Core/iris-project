"""Per-turn data path.

The live loop carries, for each turn, the text transcript and a reference to the
time-sliced audio clip for that turn. It never carries audio bytes, and it does
no tone or tempo analysis on the device. Post-processing results, if they ever
arrive from the server side, attach to a turn afterwards as annotations.
"""
from dataclasses import dataclass, field, asdict


@dataclass(frozen=True)
class ClipRef:
    """Pointer to a locally stored audio slice for one turn. Not the audio itself."""
    local_path: str
    start_s: float
    end_s: float
    sha256: str | None = None

    def __post_init__(self):
        if self.end_s < self.start_s:
            raise ValueError("clip end precedes start")
        if "://" in self.local_path:
            raise ValueError("clip reference must be a local path, not a URL")

    @property
    def duration_s(self) -> float:
        return round(self.end_s - self.start_s, 3)


@dataclass
class Turn:
    turn_id: str
    speaker: str            # "user" or "agent"
    text: str
    clip: ClipRef | None = None
    post_annotations: dict = field(default_factory=dict)  # filled later by server-side post-processing

    def live_payload(self) -> dict:
        """What the live loop is allowed to carry: text plus the clip reference."""
        return {
            "turn_id": self.turn_id,
            "speaker": self.speaker,
            "text": self.text,
            "clip_ref": asdict(self.clip) if self.clip else None,
        }

    def attach_post_annotations(self, source: str, data: dict) -> None:
        """Attach tone/tempo results produced off-device. Never computed here."""
        self.post_annotations[source] = dict(data)
