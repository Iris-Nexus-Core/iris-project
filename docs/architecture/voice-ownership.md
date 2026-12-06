# Voice relay and voice ownership

**Code:** `src/voice-ownership/`

Directed on 2026-11-27 (Phase A built the same night, box only). Goal: Iris curates her own context, reads every backend reply before it is spoken, and reshapes it into her own cadence.

* `adapter/` - transport adapters (Mock working; GrokBotWindow adapter; direct API stub kept off).
* `launcher/` - box launcher, call control (`callctl.py`) and PC-side host files.
* `triage/` - rule-based reply triage stages.
* `tts/`, `voice_layer/` - TTS interface (Piper and Kokoro-82M CPU voices installed alongside, 2026-12-01) and voice-layer spec.
* `interrupt/` - offline interrupt decision logic.
* `context_cortex/`, `live_cortex/` - context cortex (Qwen3-4B phase 1, shadow then evaluate-and-adjust between calls, 2026-11-28).
* `shadow_pipeline/`, `shadow_eval/` - shadow runs and post-call review of packets.

Status notes from CHANGELOG: the voice loop was built end to end on the box on 2026-12-01 with live sends off; echo guard, turn merge and stale-turn fixes followed the same day.

See also: [overview](overview.md), [decisions](../decisions/README.md).
