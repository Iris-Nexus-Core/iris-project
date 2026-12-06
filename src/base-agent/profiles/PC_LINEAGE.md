# PC lineage: how Drayden's PC build layers on the base


**Purpose.** To state how the later PC build relates to this base, so the two stay one codebase rather than two forks.

**Terms.** *Base*: this package, the usability backbone. *Layer*: code that adds to the base without changing its protected invariants. *PC build*: Drayden's Windows PC variant (`pc_lineage` in `base_agent/perception.py`).

2. **Same invariants.** The perceptive-window invariant (own prior replies in full), the allow list (deny by default), the stall rule and the interruption trait apply unchanged. *Reason:* these were set by Drayden as properties of the backbone, not of a device.
3. **Perception differs only by input.** The PC has two-way audio taps and a turn watcher, so tone and tempo can be measured locally there; the phone sends recorded clips to server-side post-processing only with consent. *Reason:* the phone cannot carry the raw stream the way the PC does (job file, Section 3B).

Status: placeholder only. The `pc_lineage` variant renders the base context plus an empty "PC layers" section.
