# Anti-interruption toggle: PC-side copies, PENDING SYNC (not pushed)

Prepared on the box 2026-11-18 (MST). Nothing here has been copied to the PC. IrisCall,
the live capture and anything running on the PC were not touched.

Files (drop-in replacements for the capture folder, C:\Users\<PC_USER>\GrokBot-CallCapture):
- silence_gate.py            gated: off = no trim, no hold events (capture runs like v3.1)
- scaffold_toggle.py         the switch reader (needs to sit beside silence_gate.py / stall_rule.py)
- stall_rule.py, stall_watch_pc.py   staged stall rule (was never deployed to the PC); off = watcher exits
- anti_interruption_scaffold.json    switch file, currently enabled=false

Effect if synced with enabled=false: the next call's capture stops trimming silence inside
turn clips and stops writing logs\<stem>.holds.jsonl (so the stall rule and pinned-layer
candidates have no hold data for that call). The You/Bot text log, .turns.jsonl timing
sidecar and audio files are unchanged. capture_call_v3_2.py itself needs no edit.
Sync only between calls (capture reads its silence config once at call start), and only after
Drayden agrees: this is the one item that would change what the live capture writes.
