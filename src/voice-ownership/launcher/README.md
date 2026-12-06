# Box launcher + GrokBotWindow adapter (2026-12-01, Drayden t3317s10209 / t3319u)

Sequence: PC `iris_box_call.cmd` -> sealed ntfy (`launch_seal.py`, own labels, features_token.txt) -> box
`box_launch_listener.py` -> `grokbot_window.py`: (1) relaunch/focus the Grok Bot app on DISPLAY=:2, (2) open the send
target and paste `opener/IDENTITY_OPENER_v1.md` (~1,150 tokens), (3) start voice chat.

## Safety switches (config.json)
- `send_target`: null. `live_sends_enabled`: false. `call_start_enabled`: false. `forbidden_targets`: ["Iris"]
  (Drayden's main Iris chat is the conversation that runs Iris; nothing is ever pasted there).
- Before any paste the header is OCR-read and must match `send_target`; before the call click the hover tooltip must
  read "Start voice chat".
- The listener is NOT running yet. Start: `nohup python3 -B box_launch_listener.py run >> logs/launch_listener.out 2>&1 &`

## Send-target options (screenshot: shots/send_targets_sidebar_2026-12-01.png)
The sidebar lists bots: Iris (main, forbidden), Record Keeper 2, Iris Test 2, Record Keeper, Iris Test; "+" at the top
of the sidebar is New Bot (docs: Get started, step 3). Each bot has its own chat.
1. A new dedicated bot (e.g. "Iris Voice") made with "+": clean chat, no mixing; needs one create step.
2. Reuse "Iris Test 2" or "Iris Test": exists now; carries old test history.
Caveat for both: a separate bot has its own memory/profile, so the opener plus packets are its whole context.

## Limits of the window method
OCR (tesseract) misreads I/l and icons (handled by an OCR-tolerant title match; "Iris Test" currently OCRs as
"(c) Test" and would fail to open, safely). Only the visible chat is read; long replies may lose their top. Fixed
1440x960 geometry; an app update can move the buttons (re-measure with `grokbot_window.py shot`). Reading via the
app's copy button or the bot transcript would be more exact.

## Call start
Button at the bottom right of the input, tooltip "Start voice chat" (the mic next to it is dictation, Ctrl+D). No
keyboard shortcut was shown for voice chat. Scripted as `grokbot_window.py call-start` (guarded, not run).

## Audio routing (evidence)
The box has no sound hardware (/dev/snd absent). PulseAudio runs with `module-null-sink` "speakers" and
`module-null-source` "mic", started with --disallow-module-loading. A voice chat started in the box app would hear
silence and play its voice into a null sink: the audio stays on the box and does not reach Drayden's phone or PC.
A bridge (PC mic -> box source, box sink monitor -> PC) would be new work and needs the PulseAudio config changed.

## Triage
- Stage 1 `triage/sorter.py`: answer | update | file, ranked pressing then ancillary, `logs/triage/pending_ledger.json`.
  Not piped into the turn.
- Stage 2 `triage/conscious_pass.py`: pass | edit | rewrite per reply, `logs/triage/conscious_pass.jsonl`; hooked into
  `adapter.GrokBotWindowTransport.send` as post-processing (rules, ~1 ms, never blocks).
- Stage 2 live option (cost note): a model rewrite only on "rewrite" decisions = one extra call per flagged reply, about
  the packet in (<= 8,000 tokens) plus ~300 out, adding roughly 0.5-2 s before speech. Price per token must be read
  from the provider's price page at the time; not assumed here. Cheaper middle path: send only the reply + reasons
  (~500 tokens in).
