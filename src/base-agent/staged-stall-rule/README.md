# Stall rule: staged PC runner (NOT deployed)

Staged 2026-11-16 on the box only. Nothing here has been copied to the PC, and
IrisCall, capture_call.py, watch_calls.py and the PC files were not touched.

Files
- `stall_watch_pc.py`: the PC runner (its own process).
- `stall_rule.py`: snapshot copy of `jobs/base-agent/stall_rule.py` at staging time
  (the runner imports it from the same folder). If the box copy changes, re-copy.

How it would run alongside watch_calls.py, with no restart
1. Copy both files into `C:\Users\<PC_USER>\GrokBot-CallCapture\stall-rule\` (new folder).
2. Start it separately, between calls:
   `C:\Users\<PC_USER>\IrisCall-Windows\.venv\Scripts\pythonw.exe stall-rule\stall_watch_pc.py`
   (add `--toast` for a silent notification). watch_calls.py, capture and IrisCall keep
   running untouched; this process only reads `logs\*.holds.jsonl`, `logs\*.turns.jsonl`
   and `capture.pid`.
3. It waits for a running capture with a fresh holds file, tails it live, and on a stall
   writes `stall-rule\stall_events.jsonl`, `stall-rule\<stem>.stalls.jsonl` and one line in
   `stall-rule\stall_status.log`. It stops following when the capture ends.
4. To stop it: create `stall-rule\STALL_STOP`. To remove it: delete the folder.

Limits
- It cannot make the Grok Bot voice service speak, and it plays nothing aloud. The status
  line reaches Drayden only as a file line or (opt-in) a silent toast he would have to look at.
- silence_gate.py is imported read-only from the capture folder if present (no .pyc written);
  otherwise the copied readers inside stall_rule.py are used.
- Not run on Windows yet: the toast and the capture.pid check are untested on the PC.
