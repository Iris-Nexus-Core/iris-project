# Context packager

**Code:** `src/voice-ownership/context_packager/`

Builds the context the voice path receives and owns the chain packet write.

* `levers.py` - named packet levers; total cap 8,000 tokens (2026-11-27).
* `api_loop.py` - the only writer of the chain packet (`awareness_chain.json`; legacy name `carried_state.json` read as fallback, ADR-0012). `write_state` merges optional `extra` before the sha.
* `awareness_core_chat.py` - `receive` / `commit` for chat; runs the linkage check on receive and rebuilds the epicenter on commit (ADR-0007, ADR-0008).
* `awareness_core_app_voice.py`, `awareness_window.py` - app-voice open/close and the bounded awareness window.
* `chat_closeout.py` - archives chat stretches verbatim and carries them into the chain with bookmarks (ADR-0013). Procedure: `CHAT_CLOSEOUT_README.md`.
* `live_context.py`, `identity_gate.py`, `package_gate.py`, `echo_guard.py`, `mic_source.py` - live refresh, first-turn identity block, turn parsing, TTS echo suppression, mic text source.

Owner-side words are stored uncapped; whole oldest entries are dropped to fit byte caps (ADR-0010).

See also: [overview](overview.md), [decisions](../decisions/README.md).
