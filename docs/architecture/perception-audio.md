# Perception and audio

**Code:** `src/perception/, src/perception-split/, src/audio-cortex/, src/audio-enrich/, src/audio-supervisor/, src/thinking-box/, src/cognitive-arch/`

* `perception/`, `perception-split/` - a separate perception channel (2026-11-18) so audio-derived signals never write into the context path; Iris pulls them when needed.
* `audio-enrich/` - non-verbal audio features for the thinking box; raw audio never leaves the PC; no voiceprints. Includes word-level ASR helpers for the PC.
* `audio-cortex/` - browser and owned-app capture sources (staged), PC-hosted pull over a quick tunnel, text channel.
* `audio-supervisor/` - observes and recycles the audio pipe; ntfy quota check; PC changes staged only.
* `thinking-box/` - clock-driven beat loop (BPM-configurable) reading new turns and summaries; relevance triage and budget; post-call contemplation can walk through the beat loop (2026-11-25). The separate 60 Hz perception/timing window stays off (ADR-0014).
* `cognitive-arch/` - activation and memory findings 1, 3 and 7, shipped off.
The live audio pipes are currently down by decision; nothing here starts them.

See also: [overview](overview.md), [decisions](../decisions/README.md).
