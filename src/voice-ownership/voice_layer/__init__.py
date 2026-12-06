"""Voice layer - DESIGN AND SCAFFOLD ONLY (Phase A). No synthesis, no audio, no cloning.

target_spec() derives Iris's original-voice parameter targets from the measured
PersonF profile (research/voice/personf_traits_live_2026-11-27.json) and the design
in research/voice/Iris_Original_Voice_Design_2026-11-27.md: keep warmth,
moderate breath and unhurried pauses; move the pitch center up and make the
tone clearer (brighter consonants, less breath). TTSEngine is the interface a
future self-hosted engine (see research/Self_Hosted_Voice_Options_2026-11-26.md)
would implement. Every method that would make sound raises NotImplementedError.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

LIORA_TRAITS = Path("/workspace/iris/research/voice/personf_traits_live_2026-11-27.json")

# Design deltas, from Iris_Original_Voice_Design_2026-11-27.md
DESIGN = {
    "f0_center_hz": (180, 190),        # PersonF median 163 Hz -> higher
    "centroid_shift": "brighter",      # PersonF 575 Hz median (dark) -> more 2-4 kHz presence
    "harmonicity_shift": "clearer",    # PersonF 4.7 dB (breathy) -> less breath
    "wpm": (150, 165),
    "pause_s": (0.3, 0.5),             # PersonF median 0.4 s
    "dynamic_range_db": (15, 20),      # PersonF 20.5 dB
    "resonance": "forward (near the mouth), not chest-led",
    "register": "steady, attentive, candid; warmth from attention, not sweetness",
}


def load_personf(path: Path = LIORA_TRAITS) -> dict:
    return json.loads(Path(path).read_text())


def target_spec(personf: dict | None = None) -> dict:
    """Return the Iris target parameter spec, each item with its PersonF reference."""
    L = personf if personf is not None else load_personf()
    lo, hi = DESIGN["f0_center_hz"]
    return {
        "identity": "original female-presenting Iris voice; not a copy of PersonF or any preset",
        "pitch": {"f0_center_hz": [lo, hi], "personf_f0_median_hz": L["f0_median"],
                  "raise_semitones_approx": round(12 * __import__("math").log2(((lo + hi) / 2) / L["f0_median"]), 1),
                  "contour": "gentle lift on open questions; settled falling ends on statements"},
        "timbre": {"keep": "warm low-mid body", "change": "clearer, slightly brighter consonants (2-4 kHz presence)",
                   "personf_centroid_hz": L["centroid_hz_median"], "target_centroid": "above PersonF's",
                   "personf_tilt_db": L["tilt_lo_vs_hi_db"], "target_tilt": "a little less than PersonF's (less dark)"},
        "breath": {"personf_harmonicity_db": L["harmonicity_db_median"],
                   "target": "some air kept, less than PersonF (higher harmonicity)"},
        "pacing": {"wpm": list(DESIGN["wpm"]), "pause_s": list(DESIGN["pause_s"]),
                   "personf_pause_median_s": L["pause_median_s"],
                   "longer_pause_before": "honest disagreement or a hard fact"},
        "dynamics": {"range_db": list(DESIGN["dynamic_range_db"]), "personf_range_db": L["level_dynamic_range_db"]},
        "resonance": DESIGN["resonance"],
        "register": DESIGN["register"],
        "pause_markers": {"<pause>": DESIGN["pause_s"], "<pause long>": [0.6, 0.9]},
        "caveats": ["PersonF numbers are from a 16 kHz, call-path capture; f0 range is inflated by octave errors.",
                    "Distinctness from PersonF must be confirmed by a listening test once a candidate exists."],
        "forbidden": ["cloning PersonF or any Grok preset", "voiceprints", "writing raw audio to disk"],
    }


class TTSEngine(Protocol):
    """Interface for a future engine (candidates: Qwen3-TTS VoiceDesign, VoxCPM2,
    Kyutai Pocket TTS, Kokoro - per Self_Hosted_Voice_Options_2026-11-26.md)."""
    name: str

    def configure(self, spec: dict) -> None: ...

    def synthesize_stream(self, text_with_pause_markers: str): ...   # yields PCM chunks in memory only

    def stop(self) -> None: ...                                       # immediate halt, for interrupt yield


class NotBuiltEngine:
    """Placeholder engine. Phase A deliberately cannot make sound."""
    name = "not_built"

    def configure(self, spec: dict) -> None:
        self.spec = spec

    def synthesize_stream(self, text_with_pause_markers: str):
        raise NotImplementedError("Voice synthesis is not started (Drayden, 2026-11-27): design and scaffold only.")

    def stop(self) -> None:
        return None
