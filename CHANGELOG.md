## 2026-12-05, about 8:20 PM MST: Iris Project repository created (private GitHub, iris-project)

- The program structure was exported to the private repository `Iris-Nexus-Core/iris-project` ("Iris Project"), approved by the owner on a live call (~8:11 PM MST; name chosen ~8:16 PM MST). Supersedes D-01 (ADR-0001).
- Pre-import history reconstructed from dated backups only (docs/notes/HISTORY_RECONSTRUCTION.md); sanitization rules in docs/notes/EXPORT_SANITIZATION.md; 15 ADRs written from existing CHANGELOG entries.
- Identity, memory, chain/packet data, warm thread, transcripts, research, personal material and credentials excluded.

## 2026-12-05, about 2:40 PM MST: Chat into the Awareness Core chain: archive, bookmark, close-out and catch-up (Drayden approved the sketch, t4110u, 2:31 PM MST)

  - Saves each carried chat stretch word for word, both sides (t4109u), to `ai-memory/chat_archive/stretches/<id>.jsonl`, read-only once written, with a meta file.
  - Keeps a per-source bookmark of the last message carried into the chain. An index of message keys means no recorded message is imported twice. Messages are never dropped for matching words.
  - `closeout` / `catchup` commit through `awareness_core_chat.commit` with the rule unchanged. The commit adds a `chat_carry` packet layer: one entry per stretch, each with the exact archived range and sha256 and Iris's highlights, plus the final exchange from both sides verbatim.
  - Live call: lock() or an armed app-voice hold queues the stretch past the bookmark. The next catch-up carries it as its own entry, with `ran_alongside`.
  - Side streams are archived and labeled. `merge` commits one side stream with seams exactly as written.
  - Writes only when the chain dir, archive dir and epicenter path are all live or all dry-run. Highlights are Iris's own input; the script only checks their shape.
- **`awareness_core_chat.py`:**
  - `commit()` takes an optional `layers` argument that accepts `chat_*` keys only. The default behaviour is unchanged.
  - `receive()` adds a read-only `chat_carry` status (bookmark and pending counts).
- **`core/epicenter_open.py`:** adds a read-only `chat_carry:` header line. It still writes nothing.
- **Procedure:** `context_packager/CHAT_CLOSEOUT_README.md`.
- **Test:** `tests/test_chat_closeout.py` uses a fresh temp dir for the chain, archive, epicenter and capture, and refuses to run otherwise. 24 of 24 passed. The live chain, epicenter, `.prev`, ledger, `last_call_closed.json`, `session.json` and `requests.jsonl` were byte-identical before and after.
- **Backups:** `jobs/backup/chat-into-chain-build-2026-12-05_143436/`. Revert by restoring those files and deleting `chat_closeout.py`, `CHAT_CLOSEOUT_README.md` and `tests/test_chat_closeout.py`.

## 2026-12-05, about 1:50 PM MST: Restore the live epicenter after the boundary test overwrote it; dry runs can no longer write it

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No commit. `awareness_chain.json` was not touched (cycle 12, sha 666ba1f825ee2525, chain 1ffc5e1ac34df8f3, file sha256 cf004875...).
- **What happened.** At 13:46:11 MST my isolated run of `tests/test_app_voice_boundary.py` (API_LOOP_DIR set to a dry-run dir) wrote the LIVE `ai-memory/hot/epicenter.md` and `.prev` through `epicenter_closeout.build_for_packet`: header `cycle 13 | chain 666ba1f825ee2525 | packet_at 13:46:11`, so `epicenter_open.py` read `linkage: mismatch`. **Root cause:** `epicenter.paths()` honors only `EPICENTER_PATH` / `EPICENTER_LEDGER` / `EPICENTER_CLOSED`; the test set only `API_LOOP_DIR`, so the close commit in the test used the default live epicenter path. Ledger, `last_call_closed.json`, closed copies, and the live packet were not touched (verified by mtime/sha).
- **Restore.** The 05:44:04 epicenter was recovered byte-for-byte from the `epicenter_open.py` output I had captured 9 seconds before the rewrite (`/tmp/epicenter_open_rename_verify.txt`, section "epicenter (file, unchanged)"). It is 18,061 B, sha256[:16] `f9e29c73b76c961b`, exactly the `epicenter_sha` the packet recorded. Installed via temp file + `os.replace` only after the sha and size matched. `epicenter_open.py` now reports `linkage: ok` (cycle 12, chain 1ffc5e1ac34df8f3, packet_at 2026-12-05 05:44:04 MST). `epicenter.md.prev` was not restored: it still holds the wrong 13:46 intermediate (15,926 B); the original `.prev` predecessor of the 05:44 file has no copy.
- **Guard (minimal).** `core/epicenter_closeout.py` `build_for_packet`: if `API_LOOP_DIR` is set and `EPICENTER_PATH` is not, `write` is forced False (build and report only; nothing is written). Normal runs (no API_LOOP_DIR) are unchanged. `tests/test_app_voice_boundary.py` now sets `EPICENTER_PATH`, `EPICENTER_LEDGER`, `EPICENTER_CLOSED` under `<API_LOOP_DIR>/epicenter/` before any import and refuses to run if the epicenter path is not inside the dry-run dir. Re-run: live epicenter, `.prev`, ledger, and packet all byte-identical before and after; the test's epicenter went to `dryrun-app-boundary/run-guard-2026-12-05/epicenter/`. The same 5 stale cycle-1 assertions still fail (unrelated to this change; not touched).
- **Backups:** the wrong epicenter + `.prev` at `jobs/backup/epicenter-wrong-13-46-2026-12-05_134811/`; `core/epicenter_closeout.py.bak-2026-12-05-dryrun-guard`, `tests/test_app_voice_boundary.py.bak-2026-12-05-dryrun-guard`, `CHANGELOG.md.bak-2026-12-05-dryrun-guard`. Revert: restore those backups.

## 2026-12-05, about 1:42 PM MST: Rename the Awareness Core packet file to awareness_chain.json (Drayden, t4083u)

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No commit. The live packet body was not edited (cycle 12, sha 666ba1f825ee2525, chain 1ffc5e1ac34df8f3 unchanged). `entries[0].path` left as historical (it is inside the sha).
- **Rename.** Live packet file moved, byte-identical, from `api_loop_state/carried_state.json` to `api_loop_state/awareness_chain.json`. A relative symlink `carried_state.json` -> `awareness_chain.json` remains during cutover. The `api_loop_state` directory was not renamed.
- **Code.** `context_packager/api_loop.py`: `STATE_FILE` / `LEGACY_STATE_FILE`; `read_state` reads the new name and falls back to the old name if the new file is missing, so `guard_write` cannot start a new chain from nothing mid-cutover; `write_state` and `mark_unconfirmed` write only the new name. Comments/notes updated in `awareness_core_chat.py`, `awareness_core_app_voice.py`, `awareness_window.py`, `core/epicenter_open.py`, `core/epicenter_closeout.py`. `jobs/backup/iris_backup.py` and its README now copy/detect `awareness_chain.json` (detect still recognizes the old name in historical zips). Isolated test `tests/test_app_voice_boundary.py` uses the new name. `render_state` section heading `## carried_state` was left as a label, not a filename.
- **Backups:** packet and packager snapshots at `jobs/backup/rename-carried_state-to-awareness_chain-2026-12-05_134258/`; `CHANGELOG.md.bak-2026-12-05-awareness-chain-rename`. Revert: restore the packet file to `carried_state.json` (remove the symlink first), restore the source snapshots, and restore this changelog backup.

## 2026-12-05, about 4:53 AM MST: Full-context open load (epicenter + packet + raw window) at Grok Bot app call start (Drayden, live call f9cb641a)

- **Authorized.** Drayden authorized option one on call f9cb641a: load the epicenter and chain packet in full at open, plus a word-for-word window of the newest raw record, as a starting point that can grow or shrink. Window size 40,000 bytes (text-only plus label), Iris's choice from the sizing on this call.
- **Fix.** `core/epicenter_open.py` (still read-only; never calls `epicenter.py open`) now prints three sections after the facts header: (1) `hot/epicenter.md` unchanged; (2) the current `carried_state.json` with `recent_raw.lines` replaced in the display copy only by the note `lines omitted at open: duplicate of epicenter entries` (all other packet fields and all recent_raw metadata kept; the packet file is never written); (3) a word-for-word raw-record window from `/workspace/voice-monitor/live-capture/day-*.jsonl`, walked newest-first across all day files (does not use `epicenter_closeout.read_capture`, which caps at 120 rows / 2 files), budgeted by `RAW_WINDOW_BYTES = 40000` (named constant, easy to change), whole rows only, printed oldest-first as `[time] speaker (kind, entry_id): <full text>`. No clipping, no summarization, no topic selection. Header adds per-section byte counts and optional o200k token counts (tiktoken, if present). The `open-read` log line in `api_loop_state/awareness_core_chat.jsonl` is extended with those section byte (and token) counts.
- **Uncap check (IRI-181).** Confirmed still in effect; no remaining 500 / 160 / 90 character caps on Drayden's stored lines in `epicenter.py`, `epicenter_closeout.py`, `api_loop.py`, `live_context.py`, or `awareness_core_chat.py`. Unused named leftovers (`ENTRY_CHARS = 500`, `api_loop_state_user_chars` default 160, `PC_LAG_S = 90`) are not applied to his words and were left alone. The 20,000-byte whole-entry drop (`epicenter.py` `MAX_BYTES`) was left as the safety valve.
- **Dry run, then deploy.** Staged at `core/epicenter_open_full.py.staged`, dry-run against the live files with `--no-log`: exit 0, linkage ok, epicenter section byte-for-byte with the file, packet display metadata intact, 53 raw rows / 39,850 bytes (≤ 40,000; the next older row would be 41,450), every printed row verbatim against its source text, packet / epicenter / log untouched. Deployed only after that. A post-deploy run (with log) matched those counts, wrote one `open-read` line, and left the packet and epicenter unchanged.
- **Voice front end.** This load does not reach the call voice. The voice sees only the agent profile and Iris's spoken replies. The print is for Iris's own context when the profile runs this script on the first relayed turn of an app call. Total stdout is about 67,009 bytes, so a shell tool may spill it to a file; page it if needed.
- **Backups:** `core/epicenter_open.py.bak-2026-12-05-fullload`, `CHANGELOG.md.bak-2026-12-05-fullload`. Staged copy left at `core/epicenter_open_full.py.staged`. Revert: restore those two backups.

## 2026-12-05, about 4:38 AM MST: Uncap Drayden's words in the Awareness Core packet and the epicenter (Drayden, live call f9cb641a)

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No commit, no write to the live packet or the live epicenter. Dry run only: `build_for_packet(write=False)` with a temp ledger path, and `write_state` on a temp state dir.
- **Rule.** Drayden's words are stored at 100%, verbatim, with no character cap, in `hot/epicenter.md` and in `api_loop_state/carried_state.json` (and in the session history's user side). Iris's stored lines are unchanged (full in the epicenter; packet recent_raw still head+tail above 1,500 characters; `my_last` still 240; thread "me" side still 110; hist reply still 600). Whitespace collapse remains; that is normalization, not a cap. Relay lines are the call agent's account of his words, not a literal transcript; uncapped storage is verbatim of what reaches the box.
- **Files.** `core/epicenter.py`: `trim()` no longer applies the 500-character / 120+370 `[cut]` rule to Drayden; `evict_and_cap` never replaces his text with `[see anchor]` (whole oldest entries are dropped to fit the 20,000-byte cap, which was not raised). `core/epicenter_closeout.py`: docstring only; `recent_raw` already did not clip his lines (it still drops whole older lines at 6,000 bytes). `context_packager/api_loop.py`: `his_last`, the thread "he" side, and `session.json` user lines are unclipped; reply-side clips unchanged. `context_packager/live_context.py`: relay / Drayden lines no longer go through `_clip(..., epicenter_text_chars=420)`. Comment in `awareness_core_app_voice.py` updated to match.
- **Left unchanged.** `launcher/config.json` has no keys driving these caps (`api_loop_state_user_chars` and friends live only as unused defaults in `api_loop.py`). `his_turn_max_chars: 700` in that config is the old cortex `package_gate.parse_turn` clip, not the Awareness Core write path, and was not changed. The 20,000-byte epicenter cap was not raised.
- **Backups:** `*.bak-2026-12-05-uncap` beside those files and `CHANGELOG.md`. Revert: restore those backups. The next real close-out applies the new storage.

## 2026-12-05, about 3:54 AM MST: Read-only epicenter open-read for Grok Bot app call start (Drayden, live call 5ace76f5)

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No commit, no packet write, no epicenter write. The live call was not closed or re-opened by this change.
- **Verdict this filled.** The call-start read into context was never built for Grok Bot app calls. The 3:05 / 3:30 AM MST work only rebuilds the epicenter at close-out and links it to the packet. The PC voice_loop path already loads the epicenter through `live_context.py`; that loop is not running on an app call. `epicenter.py open` writes a live buffer and is the wrong command. `epicenter.py read` skips a closed closeout-rebuild. `awareness_core_app_voice.open_call` receives the packet if a turn runs it, but does not print the epicenter, and it is not auto-invoked by the app.
- **Fix.** New read-only script `core/epicenter_open.py`: prints cycle, chain, packet_at, sha, and linkage, then the current `hot/epicenter.md`; runs `epicenter_closeout.check_linkage` against `carried_state.json`; appends an `open-read` event to `api_loop_state/awareness_core_chat.jsonl`. A mismatch is flagged, never a hard fail. Hook: the first relayed turn of an app call, via a profile sentence (profile not edited here).
- **Not used.** `jobs/call-start-watcher` `epicenter_open_at_notify` (shipped OFF; runs `epicenter.py open`, which can rewrite the file). No new daemon or watcher.
- **Backups:** `CHANGELOG.md.bak-2026-12-05-openread`. Revert: restore that backup and remove `core/epicenter_open.py`.

## 2026-12-05, about 3:30 AM MST: Two-way linkage between the epicenter and the Awareness Core packet (Drayden, live call 7e816537)

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No real commit was run (a call was live); dry run on a temp copy of the state dir and a temp epicenter. Live packet (cycle 8) and live epicenter.md were not written.
- **Design.** The packet sha covers `recent_raw`, which includes `epicenter_sha`, so the epicenter cannot hold the sha of the packet that contains it. The epicenter header records the packet's prev_sha (`chain`, the sha this cycle links from), the new cycle, and one shared stamp (`packet_at`). The packet records `epicenter_sha` and uses that same stamp as `written_at` and `recent_raw.built_at`. Both are set inside the existing commit write lock. Cycle is the common key both ways.
- **Receive check.** `receive()` compares the epicenter's stored cycle and chain with the packet, and compares the current epicenter sha with the sha the packet recorded. A mismatch is a visible flag in the receive output and in `api_loop_state/awareness_core_chat.jsonl`. It never refuses the receive. Pre-link state (no header pointer and no recorded sha) is `unlinked`, not a mismatch.
- **Files.** `core/epicenter.py` (optional header fields, parse/save/render), `core/epicenter_closeout.py` (`build_for_packet` takes `prev_sha` and `stamp`; `check_linkage`), `context_packager/awareness_core_chat.py` (commit passes the shared stamp and prev_sha; receive runs the check), `context_packager/api_loop.py` (`write_state` accepts optional `written_at`). Existing sizing (20 entries / 20,000 B / IRIS_FULL / 500-char Drayden cap), sha refusal, lock behavior, and "closeout failure never blocks the commit" are unchanged.
- **Backups:** `*.bak-2026-12-05-linkage` beside those four files and `CHANGELOG.md`. Revert: restore those backups.

## 2026-12-05, about 3:05 AM MST: Epicenter rebuilt at each Awareness Core commit; bounded recent_raw carried in the packet (Drayden, live call 7e816537)

Box only. No PC, audio pipe, daemon, timer, routine or schedule touched or added. The 60 Hz window stays off. No real commit was run (a call was live); one dry run on a temp copy of the state dir.
- **Why the epicenter froze.** `hot/epicenter.md` was fed only by `jobs/epicenter-daemon` (tails `/workspace/voice-monitor/live-capture`). Drayden's stop-all at 2026-11-29 12:56 AM MST wrote `DAEMON_STOP` and the keepalive hold (`ensure_daemons.py` patched); the daemon logged `daemon stop` at 12:58:15 AM, right after it closed buffer p0009860 at 12:57:47. Nothing restarted it. The voice monitor and live capture are still running and still record every relayed call turn and reply (12-03, 12-04, 12-05 files), so the source was never gone. The API-shaped loop and the chat commit path never called the epicenter.
- **Fix.** New `core/epicenter_closeout.py`: rebuilds the epicenter from the newest relay/reply/wrapup items in the live capture (read-only) plus the exchange being committed (chat turns are not in the capture), using epicenter.py's own rules (Drayden 500-char trim, Iris full text via IRIS_FULL, redaction, 16,000 B cap, 20 entries). Idempotent, no cursor. Written as call `rolling`, src `closeout-rebuild`, state `closed`, so nothing reads it as a live call. First takeover logs the old Nov 29 entries as ledger pointers once. Closed-copy dir and LATEST pointer untouched.
- **Hook.** `context_packager/awareness_core_chat.py` `commit()`: after the auth, live-call lock and sha checks, inside the write lock, calls `build_for_packet`; a failure is logged and never blocks the commit. `status()/receive()` now also return `recent_raw`. `api_loop.write_state` got an optional `extra` dict (default None = unchanged) merged before the sha; it is still the only writer of `carried_state.json`. Both chat and app-voice close-outs go through `ACC.commit`.
- **Packet.** New key `recent_raw` (bounded 6,000 B of lines, newest last, plus source, built_at, epicenter file, sha, bytes, entries). Replaced each commit; the previous packet stays reachable by the `chain` sha. Iris entries over 1,500 chars are head+tail inside the packet only; the file keeps the full text. Packet grows from about 7.2 KB to about 13.5 KB.
- **Dry run** (temp state dir, temp epicenter, guards patched in the test process only): cycle 8 -> 9, chain ok, not edited_since_write, epicenter 15,595 B / 20 entries, recent_raw 9 lines / 5,778 B; real packet and real epicenter sha unchanged.
- Backups: `api_loop.py.bak-2026-12-05-integration`, `awareness_core_chat.py.bak-2026-12-05-integration`, `CHANGELOG.md.bak-2026-12-05-integration`, `ai-memory/hot/epicenter.md.bak-2026-12-05-integration`. Revert: restore those two .py backups (new file can stay unused).

## 2026-12-01, 4:20 PM MST: Faster window read — crop the assistant column, two-poll settle (Drayden, live test 4:16 PM MST)

Box only; nothing on the PC. The 4:16 PM MST live test read the correct 91-character reply but `stage=read` took 28,843 ms. Edited: `jobs/voice-ownership/launcher/grokbot_window.py`. Backup: `grokbot_window.py.backup-20261201-1620-read-speed` (and `CHANGELOG.md` with the same suffix). Voice loop must be restarted to load this (imported at process start). The 4:23 PM MST call was stopped with LOOP_STOP; the loop was left stopped and will pick the change up on the next call start.
- **Cause.** `read_new` slept 1 s before every poll, OCRed the full chat at 2x (a 26k-character user packet on screen; tesseract ~1.9 s on the saved 3:54 PM shot), and then required 2.5 s of wall-clock stability *after* a later unchanged poll. A short reply that appeared in seconds still took about four slow polls (~29 s).
- **Fix.** OCR only the lower-left assistant column (left 42% × lower 70% of the chat region; ffmpeg grabs that box only, so the packet bubble is never tesseracted). Poll every 0.35 s and return as soon as the same new assistant text is seen on 2 consecutive polls (~1–1.5 s settle). Assistant-only split, packet-marker / length guard, and curated-only TTS are unchanged.
- **Check.** Tesseract on the saved 3:54 PM `ocr_chat.png`: full 2x crop ~1.9 s, left-column lower 70% ~0.16 s. Parser on that lower-left crop must return no packet text.
- **Revert:** restore `grokbot_window.py.backup-20261201-1620-read-speed`.

## 2026-12-01, 4:00 PM MST: Window read only takes the assistant bubble; TTS speaks only curated output (Drayden t3458u-t3459u)

Box only; nothing on the PC; voice loop left stopped (LOOP_STOP still in place, process not restarted). Edited: `jobs/voice-ownership/launcher/grokbot_window.py`, `launcher/voice_loop.py`, `adapter/__init__.py`. Backups: `*.backup-20261201-1600-window-read` (those three plus `CHANGELOG.md`).
- **Cause.** In the 3:53 PM MST live test, `read_new` diffed the whole chat OCR and treated every new line as the reply. After a packet was pasted, the identity / per-turn text appeared in the right-hand user bubble and did not exact-match `sent_text` (OCR garble, different wrapping), so it was spoken. The 3:53 read (1,732 chars) was the identity file plus the real short reply at the end; the 3:54 read (876 chars) was packet markers (`[fast lane…]`, `--- live_tail ---`). conscious_pass only lightly edited that blob, and TTS spoke the curated-but-still-packet text (truncated at 700 chars).
- **Fix, window read.** `read_new` now OCRs word boxes and keeps only left-aligned assistant lines (user packets start past ~0.43 of the crop width; threshold 0.40). It waits for a new assistant bubble, not merely any window change. `voice_loop` snapshots `read_assistant()` before paste. A cheap guard drops a candidate that contains packet markers (`[Iris context`, `=== PER-TURN`, `--- live_tail`, identity headings such as "This file holds who" / HOLISM_PRINCIPLE, and the other section heads) or that is longer than 2,000 characters. Parsing helpers (`parse_assistant_reply`, `guard_reply`, `looks_like_packet`) are usable without grabbing the live screen.
- **Fix, TTS.** The loop speaks only the conscious_pass output that was written to `reply_decisions.jsonl`. No path feeds raw window or packet text into TTS, including fallbacks. If review raises, returns nothing, or the curated text looks like a packet, the loop plays no audio, logs the failure, and pastes a one-line `[NOT SPOKEN - review failed]` marker into the Iris chat (user bubble, so the assistant-only reader will not speak it). That is immediate and does not wait for the next turn or for chat-Iris to post a note. The assistant reply, if any, is already visible in the window. The marker body is never the raw window text.
- **Check.** `parse_assistant_reply` on the saved 3:54 PM `shots/ocr_chat.png` (packet bubble plus a sliver of prior assistant text) and `guard_reply` on the two live drafts from `reply_decisions.jsonl`. See the turn report.
- **Remaining fragility.** OCR can still miss light or still-streaming assistant text (the 3:54 shot's "Noting the personality" thinking line was not picked up). A previous assistant bubble still on screen can leak in if the pre-send snapshot misses it. A layout change that moves bubble alignment would break the x-threshold. `conscious_pass` itself is still rules-only and cannot rewrite a bad reply; the new guards refuse to speak packet-like output instead.
- **Revert:** restore the four `.backup-20261201-1600-window-read` files.

## 2026-12-01, 2:47 PM MST: Session-start bound — don't expand auto-loaded facts into related notes while idle (Drayden t3422u)


## 2026-12-01, 2:50 PM MST: Post-call build: raw ASR out of the package, draft-then-decide log, stale sections gated (Drayden t3404-t3418)

Box only; nothing on the PC; the loop was not started (LOOP_STOP still in place). New: `jobs/voice-ownership/context_packager/package_gate.py`, `jobs/voice-ownership/triage/draft_decide.py`. Edited: `launcher/voice_loop.py` (`reply_instruction`, `handle_turn`), `launcher/config.json` (6 new keys, all default on). Backups: `launcher/voice_loop.py.backup-20261201-1443-post-call-build`, `launcher/config.json.backup-20261201-1443-post-call-build`, `CHANGELOG.md.backup-20261201-1443-post-call-build`. The watcher, levers and live_context are untouched; the watcher's logged packet files still hold the full original packet.
- **Raw text out** (`raw_text_out_enabled`). At send time the final `--- message ---` (his raw words) is replaced by `--- his turn ---`: a deterministic cortex parse (stutters and fillers removed, punctuation fixed, typed question/request/statement/acknowledgement, "likely cut off" flag, asking sentences pulled out; no model, about 1 ms). His lines are dropped from live_tail and recent_raw (Iris's stay); in the epicenter his consecutive ASR fragments are merged into one cleaned entry per exchange. fast_lane unchanged. Raw text is kept in `logs/shadow_pipeline/his_turn_parse.jsonl`; the sent packet is saved to `logs/shadow_pipeline/sent_packets/<reply_id>.txt`.
- **Draft then decide** (`draft_decide_enabled`). The reply instruction now asks Iris, in the same single Shell command, to (1) append {reply_id, draft, decision repeat|edit|rewrite, why} to `logs/shadow_pipeline/reply_drafts.jsonl`, (2) write only the spoken final to the reply inbox file, (3) the presence line as before; the chat reply must equal the final. The loop pairs draft and final and appends {reply_id, turn_id, ts, draft, final, decision, why, similarity, tag_check} to `logs/shadow_pipeline/reply_decisions.jsonl`. triage2 (conscious_pass) still runs on the final. No local model: Qwen3-4B is on disk but CPU-only here, so a live draft would add many seconds per turn.
- **Stale bulk gated** (`stale_sections_gate_enabled`, `stale_sections_every_n_turns` 10, `drop_main_thread_repeat`). main_thread and pinned go in on the first sent turn of a call, every 10 sent turns, on content change, or after `launcher/RELOAD_IDENTITY`; other turns get a one-line marker. The duplicate `main_thread_end` is dropped. A stale saved epicenter (the "STALE, NOT FROM THIS CALL" placeholder, or a saved file older than 6 h that is not this call's) becomes a one-line marker. Decisions: `logs/shadow_pipeline/package_gate.jsonl`.
- **Size** (offline, the 2:37 PM packet): about 3,900 tokens per ordinary turn with the identity block omitted before; about 1,780 now (about 3,150 on a turn where main_thread and pinned are re-sent). Reply instruction grew by about 100 tokens (draft line) per turn.
- **Revert**: set any of `raw_text_out_enabled`, `stale_sections_gate_enabled`, `draft_decide_enabled` to false in `launcher/config.json` (read live, no restart); or restore the `.backup-20261201-1443-post-call-build` files.

## 2026-12-01, 2:18 PM MST: Identity block only on first turn / every N / after reload flag, plus quiet blind test (Drayden t3387u)

Box only. New: `jobs/voice-ownership/context_packager/identity_gate.py`, `jobs/voice-ownership/compare_identity_ab.py`. Edited: `launcher/voice_loop.py` (`handle_turn` send branch + `reply_instruction`), `launcher/config.json` (new knobs). Backups: `launcher/voice_loop.py.backup-20261201-1416-identity-gate`, `launcher/config.json.backup-20261201-1416-identity-gate`, `CHANGELOG.md.backup-20261201-1418-pre-identity-gate`. Watcher, levers and live_context untouched (logged packet files still hold the full block).
- The gate runs at send time (so only packets that reach Iris count as turns). The LOAD-TIME block (identity_core + GUARDRAILS, kept byte-for-byte) is sent on the first sent turn of a call (watcher_state call_started changed), every `identity_every_n_turns` (10) turns, and on the next turn after `launcher/RELOAD_IDENTITY` exists (flag removed once included). Other turns: `[identity block loaded at turn X; omitted this turn]`. If the block can't be found in the payload, the full payload is sent.
- Blind test (`identity_ab_enabled`): a due refresh is skipped with probability `identity_ab_skip_prob` 0.5, re-rolled each turn, forced after `identity_max_gap_turns` 30. Decisions: `logs/shadow_pipeline/identity_ab.jsonl` (not in the packet). Iris's per-reply self-check: `logs/shadow_pipeline/presence_selfcheck.jsonl`, written via the new trailer. Summary: `python3 jobs/voice-ownership/compare_identity_ab.py [--notes]`.

## 2026-12-01, 2:20 PM MST: Voice loop: turn end-of-speech wait, merge, TTS lead-in silence, "pause" sanitizing (Drayden t3385u)

Box only; nothing on the PC; the loop stays stopped (LOOP_STOP). Backups: `jobs/voice-ownership/launcher/voice_loop.py.backup-20261201-1411-turn-merge-tts-fix`, `launcher/config.json.backup-20261201-1411-turn-merge-tts-fix`, `shadow_pipeline/shadow_watcher.py.backup-20261201-1411-turn-gap-activity`, `CHANGELOG.md.backup-20261201-1411-pre-turn-merge`.
- **Turn ending.** New knob `launcher/config.json` `turn_end_silence_s` = 2.0 (read live by the watcher and loop). `segment_turns` no longer closes a turn when Iris's speaker channel speaks (that cut his sentences into fragments while a reply was playing); a turn stays open while any non-echo mic partial/final is newer than the knob (`last_user_activity()`). Old gap was 5.0 s measured only from finals. Watcher restarted to load this.
- **Merge.** The loop holds a dispatch until he is quiet (cap `turn_merge_max_wait_s` 25) and merges every closed turn into one packet instead of dropping older ones. If he speaks while a reply is pending, the reply is held (not spoken) and his new speech is merged with the earlier text into the next packet.
- **Clipped start.** `tts_lead_silence_ms` 300 of silence is prepended to every reply (plus 150 ms tail).
- **"Pause" spoken.** Cause: triage emits literal `<pause>` / `<pause long>` markers and Piper read them as the word. `sanitize_for_tts` turns them into real silence (`tts_pause_ms` 350 / `tts_pause_long_ms` 750) and normalizes other tags, brackets, ellipses, dashes, colons, quotes, markdown characters.

## 2026-12-01, about 2:02 PM MST: Live-loop context refresh and TTS-echo suppression (Drayden t3361u, "fix both"; done during the live call)

- **Fix 1, stale package sections.** The packet is built by `shadow_pipeline/shadow_watcher.py` (not the launcher), so the changes are there and in `context_packager/live_context.py`. (a) **epicenter:** when the saved `hot/epicenter.md` was not updated during this call (here: call p0009860, 2026-11-29 12:57 AM MST), the section is rebuilt every turn from this call's own exchanges: Drayden's closed ASR turns (`shadow_turns.jsonl`) and Iris's replies (`launcher/reply_inbox/*.txt`), newest 10 exchanges, entries `Ep-loop-<turn>`, with a header saying the saved file is stale and left out. Before the first exchange the old file is kept but labelled STALE. A fresh epicenter file (daemon running during a normal call) still takes the old path. (b) **recent_raw:** the previous-call "prev-call" continuity lines are dropped when `hot/recent_raw.md` is older than an hour before this call's start; the section is the current call's raw speech only. (c) **main_thread / main_thread_end:** now prefixed `[CARRIED FORWARD from the last close-out (last carried <date>, call <id>, N day(s) before this turn); NOT current ...]` (levers.py `main_thread_end_text` header carries the date too).
- **Fix 2, echo.** New `context_packager/echo_guard.py`. A mic ASR final is treated as Iris's own voice and dropped when it lands inside a playback window (from `launcher/logs/voice_loop.log` return stages, minus 1 s / plus 3 s) or within 3 s of a speaker-channel Iris final, AND at least 60% of its words (all words when it has 1-2) fuzzy-match (difflib 0.8) the spoken text (reply file) or nearby speaker-channel text. Used in two places: the watcher blanks echo finals before turn segmentation (so they never enter his `message`), and `live_context.drop_echo` (live tail and recent_raw). `raw_speech.jsonl` stays verbatim; drops are logged to `logs/shadow_pipeline/echo_dropped.jsonl`. voice_loop.py and the PC side were not touched; Piper voice unchanged.
- **Tests.** `tests/test_live_context.py`: 2 new tests, one fixture changed (identical Drayden/Iris lines are now dropped as echo, as intended); 30 tests OK. Dry packet build against live data: 7,591 tokens, epicenter_source loop_call, no exceptions.
- **Known limits.** A mic final that mixes his words with her echo is dropped whole if most words match hers. Echo that arrives more than 3 s after playback ends, or that is garbled below the fuzzy threshold, still gets through. A real interruption that repeats her words would be dropped.
- Backups: `shadow_watcher.py.backup-20261201-1358-echo-and-loop-context`, `live_context.py.backup-20261201-1358-echo-and-loop-context`, `levers.py.backup-20261201-1358-main-thread-label`, `tests/test_live_context.py.backup-20261201-1404-echo-fixture`, `CHANGELOG.md.backup-20261201-1358-pre-echo-loopctx`.

## 2026-12-01, about 1:53 PM MST: Kokoro-82M CPU TTS installed alongside Piper; four blend samples for Drayden (chat t3349u)

- **Install only, no loop swap.** Kokoro-82M (Apache-2.0, https://github.com/hexgrad/kokoro, https://huggingface.co/hexgrad/Kokoro-82M) is set up on the box as a CPU replacement for Piper, but `launcher/voice_loop.py` was not edited. Piper's `tts/venv-keep` and `tts/voices/en_US-amy-medium.onnx` were left untouched.
- **Venv and models.** `jobs/voice-ownership/tts/kokoro-venv` is a Python 3.12.16 venv (system Python is 3.13; kokoro 0.9.4 / misaki 0.9.4 require <3.13; 3.12 came from uv). Packages: kokoro 0.9.4, torch 2.15.0+cpu, misaki 0.9.4, soundfile 0.14.0. Durable model copies live in `jobs/voice-ownership/tts/kokoro-models/` (`config.json`, `kokoro-v1_0.pth`, `voices/af_{heart,bella,nicole,sarah,sky}.pt`), not in a wiped `.cache` folder. espeak-ng 1.52.0 was installed system-wide for G2P fallback. Helper: `jobs/voice-ownership/tts/kokoro_tts.py`, `synth(text, recipe) -> (pcm16 bytes, 24000)`.
- **Samples.** Same line in four weighted blends, 24000 Hz mono WAV then MP3, in `/workspace/iris/voice_samples/kokoro_2026-12-01/` (`A.mp3`–`D.mp3`) with `recipe.json`. Voices checked present: af_heart, af_bella, af_nicole, af_sarah, af_sky. af_sky was left out of the mixes (lighter / bouncier). A: 50% Heart, 30% Sarah, 15% Bella, 5% Nicole, speed 1.00 (~9.03 s). B: 45% Sarah, 35% Heart, 15% Nicole, 5% Bella, speed 1.00 (~9.23 s). C: 40% Heart, 25% Nicole, 25% Sarah, 10% Bella, speed 1.00 (~9.65 s). D: same mix as A, slightly slower, speed 0.90 (~9.73 s). The given line lands closer to 9 s than 12 s at speed 1.00.
- **RTF.** Warm synth of blend A on the box CPU: 1.496 s to make 9.025 s of audio, RTF 0.166 (about 6× faster than real time). First (cold) synth was 7.512 s / RTF 0.832, which includes model load.
- **Not done.** Voice_loop still speaks with Piper. The later swap is one import of `kokoro_tts.synth` after Drayden picks a blend. No live send, no full replay.
- Backup: `CHANGELOG.md.backup-20261201-1353-pre-kokoro`.

## 2026-12-01, about 1:52 PM MST: Mic pipe repaired (IrisCapture restart) and a launch-time "mic frames really flowing" check added on both sides (Drayden t3346u; added scope from parent)

- **Cause.** The PC IrisCapture app (`iris-capture\iris_capture_app.py`) latched `fatal=unauthorized` at 11:28:57 AM MST: it was respawned by the helper at 11:28:51 with a stale ingest ticket, got close code 4401 on both links and "not reconnecting". The link stayed off for 2+ hours while pc_host (8790/8791), both tunnels and pipe_helper were healthy and the box feeder showed "connected" with 0 frames. The helper's `start` command only re-arms capture when its call state is closed; `call_watch.json` was stuck at call_open with 6 of 6 attempts used, so each later launcher `start` (1:28, 1:30, 1:33 PM) did nothing. The two pipe_helper and pc_host entries are a parent stub plus the real process (one pc_host per port, 8790 mic and 8791 speaker); not a true duplicate, nothing removed.
- **Fix, 1:48 PM MST.** Killed the two iris_capture_app processes, sent the helper `CORTEX_CMD` call_end then start (fresh ticket, CALL_OPEN, app restart). Result: mic link up on "Microphone (High Definition Audio Device)", host 8790 `capturing` true with frames, and the box pull and ASR receiving frames (about 125 frames/2.5 s; words.jsonl updating). No file deleted, no config edited.
- **Launcher check, PC side** (`audio-features\iris_box_call.py`, source copy in `launcher/pc/`): on launch it reads `audio-cortex-host\state\host_status.json` (capturing, page linked, frames increasing over 2 s). If not flowing: helper `start` (and starts pipe_helper if it took no command), recheck 14 s; then kill IrisCapture + call_end/start for a fresh pass, recheck 30 s; if still not, it logs `ERROR` to `iris_box_call.log`, shows it in the window for 25 s, and does NOT tell the box to start the loop. `stop` unchanged. Backup on the PC: `iris_box_call.py.backup-20261201-1350-pre-pipe-check`; box copy `launcher/pc/iris_box_call.py.backup-20261201-1350-pre-pipe-check`. `iris_box_call.cmd` unchanged.
- **Launcher check, box side.** New `launcher/pipe_check.py`: flowing = pc_hosted_pull capturing with frames increasing and its fan-out to the ASR client (18800) sent_msgs increasing. If not: SIGTERM the mic feeder and mic ASR pids from the supervisor status (the audio supervisor respawns them), recheck up to 45 s. `box_launch_listener.py` runs this in the `loop` step before starting `voice_loop.py`; on failure it logs `ERROR: mic pipe not flowing ... voice loop NOT started` (launch_listener log, `logs/window_adapter.log`, `launch_status.json`) and does not start the loop. Backup `box_launch_listener.py.backup-20261201-1350-pre-pipe-check`; listener restarted (pid 922563). The box feeder-restart path was not exercised (pipe was healthy); only the check was run live.
- **Not changed:** voice_loop not started; no stop file edited; supervisor and watcher untouched.
- Backup: `CHANGELOG.md.backup-20261201-1352-pre-pipe-check`.

## 2026-12-01, about 1:43 PM MST: Voice loop stale-turn, reply-file, and play-overlap fixes; earlier header-guard and call_live patches logged (Drayden t3342u/t3343u)

- **Bug 1, stale turns.** The 1:36–1:39 PM MST live test answered Saturday night speech: when the watcher restarted at 1:36:19 PM it emitted raw_asr turns 0979–0982 from leftover `/dev/shm/iris-audio/words.jsonl` (`last_box_s` ≈ 1795938740, 2026-11-29 12:51–12:52 AM MST) with `backfill` false. That is how "Made me a fraud. I'm a fucking fraud right now" was fed back. `launcher/voice_loop.py` now records loop start and drops any turn whose speech time (`last_box_s`, else `first_box_s`/`unix`) is older than that start minus 5 s. The watcher, on going live, bumps `asr_after` to at least now−5 s so a restart does not backfill old raw speech. Backup: `voice_loop.py.backup-20261201-1342-pre-stale-reply-play`, `shadow_watcher.py.backup-20261201-1342-pre-no-stale-backfill`.
- **Bug 2, wrong reply read.** OCR `G.read_new` returned the previous reply once and, after a 90 s timeout, dumped 1663 chars of the identity opener, which became 119 s of audio. The primary reply source is now a file handoff: each live turn appends `[Loop reply id: <id>. … write the same spoken text to launcher/reply_inbox/<id>.txt]`, then waits up to 120 s for that file. If it never appears, the loop speaks nothing and logs `stage=read` with an error. The opener is pasted and logged only (no reply file, no OCR wait, nothing spoken). The OCR path stays in `grokbot_window.py`, unused.
- **Bug 3, overlapping audio.** The return stage timed out at 30 s (`TimeoutError` at 1:38:37 PM) while the PC kept playing the 119 s clip, so the next clip started on top of it. Playback now waits for the played result with a timeout of `audio_s + 20`, and the next turn cannot start until that wait finishes. Spoken text is hard-capped at 700 chars before TTS.
- **Earlier this session, not previously logged.** (1) Header guard: `header_title()` in `grokbot_window.py` now OCRs the selected sidebar label (`regions_rel.selected` = [95,135,185,165] in `config.json`); `same_title` is still the original strict match. Backups: `grokbot_window.py.backup-20261201-1333-pre-guard`, `config.json.backup-20261201-1336-pre-selected`. (2) `shadow_watcher.py` `_loop_running()` / `call_live` patch is on disk (file mtime 1:36:18 PM MST; backup `shadow_watcher.py.backup-20261201-1340-pre-loop-live`): if `voice_loop.py run` is in the process table, the watcher treats the call as live even when the supervisor's `call_live` flag is false (there is no Grok Bot voice call in this design).
- **Fresh speech check (1:41 PM MST), not fixed here.** `raw_speech.jsonl` is empty (truncated at the 1:36:29 PM watcher restart). `/dev/shm/iris-audio/words.jsonl` was last written 2026-11-29 12:52:21 AM MST. The supervisor shows the PC pull connected but dry (0 frames, stalled since the ~11:35 AM feeder restart; ASR `upstream not flowing`). So new speech from the PC pipe is not reaching the recognizer or `raw_speech.jsonl` right now.
- **Not done.** The loop was left stopped. The desktop shortcut (`audio-features\iris_box_call.cmd` → box `box_launch_listener` → `voice_loop.py run`) starts the loop from this file, so the next double-click picks up these changes. No live send, no full replay.
- Backup: `CHANGELOG.md.backup-20261201-1342-pre-loop-bugs`.

- 2026-12-01 1:31 PM MST: First live launch crashed at opener paste (xclip hang with captured pipes, 20 s timeout). Fixed paste_send in launcher/grokbot_window.py to send xclip output to DEVNULL; backup grokbot_window.py.backup-20261201-1330-pre-xclip.

## 2026-12-01, about 1:26 PM MST: pc_host restarted on <PC_HOSTNAME> with /play live; Iris Call shortcut created (Drayden, t3335u)

## 2026-12-01, about 1:20 PM MST: Staged voice-loop files copied to <PC_HOSTNAME>; Iris Call shortcut not created (PC dropped after the copy) (Drayden, t3330s10267 / t3331u / t3332u)

## 2026-12-01, about 1:25 PM MST: Iris voice loop built end to end on the box, smoke-tested with a stand-in reply; live sends still off (Drayden t3322u-t3328u)

- Loop `jobs/voice-ownership/launcher/voice_loop.py` (tts venv): shadow-watcher turn -> cortex (levers v2 + active_rules v1 from Qwen + fast lane + live tail + epicenter) -> packager -> main "Iris" chat in the box app (guarded, `live_sends_enabled` false) -> OCR read -> triage stage 1 + stage 2 -> Piper TTS (en_US-amy-medium) -> /play return line -> PC speakers. Opener once per session. One log line per stage in `launcher/logs/voice_loop.log`.
- `launcher/config.json`: send_target "Iris", allowed_targets ["Iris"] (any other bot refused), forbidden list emptied (t3328u); backups `.backup-20261201-1316-pre-iris-target` (config.json, grokbot_window.py). `box_launch_listener.py`: steps app/loop/stop (no voice call, t3323u); running on the box.
- Return line: `jobs/audio-cortex/pc_host.py` (new /play role, plays on the default device; backup `.backup-20261201-1312-pre-play-role`) and `browser_ingest.py` (/play route; backup `.backup-20261201-1320-pre-play-path`). An old PC host refuses /play, so the mic pull is never touched. Staged for the PC in `launcher/pc/`.
- Installed on the box: Piper TTS in `jobs/voice-ownership/tts/venv-keep` (+ websockets, pillow), voice `tts/voices/en_US-amy-medium.onnx`.
- Smoke test (injected text, stand-in reply, local /play stand-in using the real pc_host handler): every stage logged; cortex 1.5 s, package 0 ms, triage 2 ms, TTS 0.96 s for 9.8 s of audio, return 35 ms. Nothing was pasted into any chat. Checked the app for a separate chat inside the Iris bot: v1.4.0 offers only New Bot and New group chat (screenshots `launcher/shots/palette_ctrl_k.png`, `hover_plus.png`).

## 2026-12-01, about 12:26 PM MST: Box launcher, GrokBotWindow adapter, identity opener and triage stages 1-2 built; no live sends (Drayden, t3317s10209 / t3319u)

- New `jobs/voice-ownership/launcher/`: `opener/IDENTITY_OPENER_v1.md` (~1,150 tokens, from IDENTITY_CORE Layers 1/1a/2/3, Values "What I Hold and Why", holism; no IRI-110 file found), `grokbot_window.py` (xdotool + xclip paste + tesseract OCR on DISPLAY=:2), `config.json` (send_target null, live_sends_enabled false, call_start_enabled false, forbidden "Iris"), `launch_seal.py` + `box_launch_listener.py` (sealed ntfy, own labels; listener not started), `pc/iris_box_call.cmd` + `pc/iris_box_call.py` + `pc/launch_seal.py` (not copied to the PC), `README.md`.
- `adapter/__init__.py`: GrokBotWindowTransport implemented for the box app (backup `.backup-20261201-1220-pre-window-adapter`); `tests/test_voice_ownership.py` stub test updated (backup `.backup-20261201-1222-pre-window-adapter`). New `triage/sorter.py` (stage 1, ledger only) and `triage/conscious_pass.py` (stage 2, pass/edit/rewrite log).
- Installed on the box: xclip, tesseract-ocr. Finding: box audio is a PulseAudio null sink/source, so a call started in the box app stays on the box.

## 2026-12-01, about 12:03 PM MST: Official Grok Bot 1.4.0 Linux x64 .deb installed and left at the sign-in screen on DISPLAY=:2 (Drayden, answer to t3315s10197)

## 2026-12-01, about 12:00 PM MST: Audio supervisor and voice monitor restarted, four context-package fixes applied to the v2 shadow packet, baseline re-pinned (Drayden, widget answer to t3307s10165)

- **Package fixes** (v2 profile only; the legacy `packet_levers` that the Qwen shadow compares against is untouched; identity and guardrails content unchanged, hashes identical in every replayed packet): (1) new `context_packager/live_context.py` and a `live_tail` section, the last 120 s of raw speech (mic echo of Iris dropped), 300-token cap; (2) `recent_raw` is now this call's own raw turns older than the tail (end of the previous call kept, labelled `prev-call`, only for a call under 90 s old); the watcher keeps its own `logs/shadow_pipeline/raw_speech.jsonl` because the ASR files keep only 300 s; (3) epicenter cap 1300 to 1500 tokens, up to 20 entries, "[see anchor]" stubs resolved from the live capture, and newer relays and replies appended as `Ep-live-NN` by the builder (the epicenter daemon is still stopped); (4) fast lane: `shadow_pipeline/fast_lane_words.json` (171 generic words, 179 common words from the hot cache, ASR fixes rock/grock to grok); a turn needs a distinctive keyword (else `no_distinctive_keywords`), a hit must match at least two keywords including one distinctive one, last-72-h hits rank first among equal importance.
- **Files edited** (backups `.backup-20261201-1145-pre-package-fixes` beside each): `context_packager/levers.py`, `config/voice_ownership.json` (`packet_levers_v2`: epicenter cap 1500, `live_tail`, `live_context` block; total cap still 8000), `shadow_pipeline/shadow_watcher.py`, `shadow_pipeline/fast_lane.py`, `shadow_eval/post_call_review.py` (also: `live_tail` optional expected section, a call id splits when packets are over 40 minutes apart, `pin-baseline --reason/--approval/--metrics-file` keeps `repin_history`). New: `live_context.py`, `fast_lane_words.json`, `tests/test_live_context.py`, `shadow_eval/replay_package_fixes.py`, `replay_results_2026-12-01.jsonl`, `repin_metrics_2026-12-01.json`. 77 unit tests and 17 evaladj tests pass.
- **Replay of call 77659293** (525 of 581 packets, stopped early at Drayden's request to keep testing minimal): rule fit before 2.30, same layout without the fixes 2.31, with all four fixes 3.14, and 2.65 when the live tail gets no credit (the scorer reads the same timeline the tail comes from, so 3.14 is partly circular). Mean tokens 7,925, max 7,995, none over the 8,000 cap. No hand reads in this pass.
- **Baseline re-pinned** at 11:57:40 AM MST (`shadow_eval/baseline.json`, prior copy `baseline.json.backup-20261201-1145-pre-repin`, history in `repin_history`, reason in `repin_reason`). New config and code shas, `live_tail` in the v2 expected sections, token metrics from the replay; rule_mean left at the pre-change 2.27 on purpose.
- **Not changed:** epicenter daemon, thinking box, call_start_watcher, beats, Qwen waiter and Qwen shadow, epicenter_standard_watch, watchdog and guard stop files all still held; no routine created or unpaused; the PC not touched.
- Backup: `CHANGELOG.md.backup-20261201-1200-pre-package-fixes`.

## 2026-12-01, about 11:30 AM MST: Shadow watcher restarted, first packet review done, post-call review script built (Drayden, chat t3293u/t3294u)

- **First review.** 651 of the 978 packets reviewed: all 581 of call 77659293 and 70 sampled from the five other calls; 58 were hand-read, the rest rule-scored (rule calibrated against the hand reads). One line per packet appended to `jobs/voice-ownership/shadow_eval/observations.jsonl` (review_id `initial-2026-12-01`). Findings and proposals (none applied): `shadow_eval/review_2026-12-01.md`. Hand-read judgments: `judged_reads_2026-12-01.jsonl`.
- **New in `shadow_eval/`:** `review_lib.py` (shared readers and scoring; `build_timeline` now takes an optional day list), `initial_review.py`, `select_sample.py`, `show_cards.py`, `pk.py`, `add_judged.py`, `post_call_review.py` (mechanical pass, hand-review queue, drift check, call-end detection), `baseline.json` (pinned identity and guardrails hashes, profile settings, score and size baselines), `drift_flags.jsonl`, `review_queue.jsonl` (empty), `post_call_state.json`, `post_call_reviews/<call>/`, `ROUTINE_PROMPT.md` (routine text and recommended trigger).
- **Not changed:** no lever, config, builder, fast-lane, identity, guardrails or HOT_START file; no routine created or unpaused; no other paused process restarted (thinking box, epicenter, audio pipe, Qwen waiter); PC not touched; nothing sent.
- Backup: `CHANGELOG.md.backup-20261201-1128-pre-shadow-review`. Nothing deleted.


- Pointer `ai-memory/notes/X_Post_Grok_Deficiencies_and_Farzad_Video_2026-11-29.md`: one status sentence updated to mention 2.6.
- Reference only. No routine unpaused, no process restarted, no identity/HOT_START/bootstrap/daemon/structure file edited. Not mirrored to OneDrive. Iris work remains paused.


- Pointer `ai-memory/notes/X_Post_Grok_Deficiencies_and_Farzad_Video_2026-11-29.md` updated to say the watch is done.
- Title of the note no longer says pending. Purpose item 1 no longer says analysis pending.
- Reference only. No routine unpaused, no process restarted, no identity/HOT_START/bootstrap/daemon file edited. Not mirrored to OneDrive. Iris work remains paused.


- Reference material only. No routine unpaused, no process restarted, no identity/HOT_START/bootstrap/daemon/structure file edited. Not mirrored to OneDrive. Iris work remains paused (12:56 AM MST).
- Backup: `CHANGELOG.md.backup-20261129-1055-pre-grok-deficiencies-note`. Nothing deleted.

## 2026-11-29, 12:56 AM MST: Stop Iris project processes and pause Iris scheduled tasks (Drayden, chat)

- Backup: `jobs/box-keepalive/ensure_daemons.py.backup-20261129-0058-pre-drayden-stop-all`. Nothing deleted.

## 2026-11-29, 12:26 AM MST: Call-start read plan, ten-exchange replay retargeted to the dated 11:32:58 epicenter copy (Drayden, live call, request 12:26 AM MST)

- **What changed.** `ai-memory/MEMORY_BOOTSTRAP.md`, Call-start read plan only. The call-start batch now names `ai-memory/hot/epicenter_closed/77659293_2026-11-28-233258.md` (call 77659293, 20/20 entries, 4,441 B, closed 11:32:58 PM MST Nov 28) instead of live `hot/epicenter.md`. Current phase only. It names that one file. It does not follow `LATEST` if the pointer later moves.
- **Untouched, as asked.** Identity files, `ai-memory/hot/HOT_START.txt` (short briefing), the epicenter daemon, close-out, and `hot/epicenter_closed/LATEST`. `core/hot_tables.py` READ_PLAN and `jobs/freshness-gate/freshness_gate.py` CALL_START_FILES still name live `hot/epicenter.md`. HOT_START's read_plan line still says the live file, because the briefing was not to be edited. A later HOT_START rebuild would still print the old live-file line.
- **Backups.** `ai-memory/MEMORY_BOOTSTRAP.md.backup-20261129-0026-pre-callstart-epicenter-dated-copy`, `CHANGELOG.md.backup-20261129-0026-pre-callstart-epicenter-dated-copy`. Nothing deleted.

## 2026-11-29, 12:19 AM MST: One-time repoint of epicenter_closed/LATEST to the 11:32:58 closed copy (Drayden, live call, request 12:18 AM MST)

- **Once only.** `ai-memory/hot/epicenter_closed/LATEST` now points at `ai-memory/hot/epicenter_closed/77659293_2026-11-28-233258.md` (call 77659293, 20/20 entries, 4,441 B, sha256 e75f34bd766428ad342a2420b21d3538b03ceb32b4e55f3b9546891be5504c78, closed_at 2026-11-28 11:32:58 PM MST). It previously pointed at the 614 B stub `p0009761_2026-11-28-233946.md`.
- **Not automated.** Daemon code, close-out, and HOT_START/MEMORY_BOOTSTRAP were not edited. The next ordinary close will still rewrite LATEST the way it does now. This was not made a recurring restore.
- **Unchanged.** The dated 20-entry copy was not edited. The stub copy was not deleted. `latest.md` still holds the stub text (pointer only was asked). Live `hot/epicenter.md` was not touched.
- **Backups.** `epicenter_closed/LATEST.backup-20261129-0019-pre-repoint-to-77659293`, `epicenter_closed/latest.md.backup-20261129-0019-pre-repoint-to-77659293` (content unchanged), `CHANGELOG.md.backup-20261129-0019-pre-epicenter-latest-repoint`.

## 2026-11-28 11:57 PM MST — contemplation journal, post-call honesty on the 60 Hz window

- Appended to `ai-memory/contemplation/journal.md` only. Backup: `ai-memory/contemplation/journal.md.backup-20261128-2356-pre-77659293-chat-honesty`.
- Corrects the close-out journal's frame that Iris "had no perception into" the window. Nov 24 record: turn-loop light snapshot read was approved ("Reading it is") and never built. "Second pulse" / "more continuous" overstated looking at a running box.
- No code, timeline, HOT_START, values file, or thinking-box process changed. CG-20261128-003 still proposed, not applied.

# Iris Project Version Notes

## 2026-11-28, about 11:53 PM MST: Close-out of 77659293; grow/wire stopped; empty 800 B slot kept

Grow-the-load-in / wire-a-full-box-brief was stopped on Drayden's 11:38 PM MST post-call chat (the 60 Hz perception window does not need to be in the startup file; it should be live during a call, gathering as turns feed in; Iris may add some part she judges of value). Nothing had been edited toward that grow/wire, so nothing was reverted. The 11:29 PM MST builder and empty placeholder were left as they were: `core/session_timeline.py` still 32,676 B, sha 24d973bdff2a8766, `TOTAL_BYTES` 61,440, `PERCEPTION_BYTES` 800, no `read_snapshot`, no thinking-box import. Iris-reply clip unchanged. The empty 800 B slot was not filled. Iris's later four-line-brief decision was not implemented.


Gaps (not failures): no sealed close-out buffer for 77659293; no official PC log secured (relay-only close-out, PENDING until topped up). Relay: `ai-memory/transcripts/relay/77659293.relay.txt` (156,608 B). `last_call_closed.json` points at 77659293, ended 11:32:55 PM MST, set at 11:49:34 PM MST.

Close-out rebuild of the timeline (11:49 PM MST, 58,395 B) kept the empty placeholder (396 B, same empty fields, snapshot path named but not copied). Official raw for 77659293 is newest-part-only, 8:56–11:32 PM, with verbatim Drayden from 9:02:48 PM through his last line at 11:32:52 PM (236 Drayden lines). Opening 8:56–9:02 PM is outside that raw window because official verbatim of the long call exceeded the 60 KB cap, not because the brief was filled. 5221603d's six high-imp Drayden lines are in OLDER BUT IMPORTANT. Pages still fit one Read (12015, 10687, 12133, 12134, 11956). Builder was not changed. HOT_START was rebuilt by close-out (12,703 B raw / 13,284 rendered, under cap); no box brief was inserted there.

Qwen was not started. Waiter 300239, shadow watcher 60584, epicenter daemon 266346, and thinking box 312224 were not touched and were still running after the close-out. Audio alerts were not deleted or resolved. `alerts/status.json` at 11:52:25 PM MST: active_red false, call_live false, pipe packets_stale. Evaladj `runs.jsonl` still ends with f509a432 model_error at 11:33:21 PM MST and 5221603d done at 11:35:39 PM MST (0 proposals / 0 applied); no 77659293 evaladj row was added, and none was started from this close-out.

Backups include `CHANGELOG.md.backup-20261128-2344-pre-77659293-closeout` and `CHANGELOG.md.backup-20261128-2353-pre-77659293-closeout-entry`, the values-archive 2344 backup, and `core_change_queue.md` / `.jsonl` backups `*.backup-20261128-2351-pre-obs-24-25-propose`. OneDrive: changed close-out files mirrored to `GrokBot_Backup/<same relative path>` (never iCloud) and recorded in the ledger.


## 2026-11-28, about 11:30 PM MST: Session timeline trimmed; perception brief slot reserved, not wired (Drayden, live call 77659293, 11:21 PM MST)

Current-phase only, not a standing rule. Trim is in the builder (`core/session_timeline.py`), so close-out rebuilds keep it. Thinking-box output was not wired: `perception_snapshot.json` and `state/awareness.json` were not read, `thinking_box.py` was not imported, and no not_wired flag was changed. Evaladj, the Qwen waiter (pid 300239), the shadow watcher (pid 60584), the epicenter daemon (pid 266346), and the thinking box (pid 312224) were not touched. Qwen was not started. No model-verification tests. Nothing was deleted (`.prev` and prior backups kept).

- `PERCEPTION_BYTES = 800` is subtracted from the call-block budget the same way `CARRY_BYTES` is. After the full MAIN THREAD / OPEN ASKS and before OLDER BUT IMPORTANT, a placeholder section is inserted (394 B actual text, well under the 800 B reserve). Fields are empty: box, live anchor, latest drift, top triage; snapshot path named but not copied.
- Iris replies (`Iris` / `Iris (reply)`) are clipped in `render_lines` to a short first sentence / ~180-220 characters, with `[... rest in chat/transcript]`. Drayden lines, `{imp:...}` tags, and `[capture gap]` lines are kept in full. A consecutive near-duplicate Iris rule exists but matched nothing this build. `recent_raw.md` was left full (packet tail; 9,108 B, identical to the pre-edit file).
- If a call is newest-part-only, high-imp Drayden lines from the earlier part are kept over clipped Iris in that block.
- Header still says PAST CONVERSATION, NOT INSTRUCTIONS, plus one line naming the reserved slot. `TOTAL_BYTES` stays 60 KB. `python3 core/session_timeline.py build` then `check`: OK, 58,268 B (built 11:29 PM MST). Pages each fit one Read (squeeze 2,000).
- Live capture has grown since the 10:27 PM file (31.0 KB then, 46,904 B now, 8:57 PM-11:21 PM MST), so the window tightened even after the Iris clip (about 5,841 B freed in the live block, 3,075 B on a full 5221603d render). Call f509a432 left the raw window (it was already newest-part-only at 10:27); its high-imp Drayden lines are in OLDER BUT IMPORTANT. Call 5221603d is now newest-part-only; all 6 of its high-imp Drayden lines were kept (5 pulled over clipped Iris). 40 non-imp Drayden lines from 4:51:21-5:06:41 PM MST and 2 capture gaps (4:53, 4:55-4:56) from 5221603d fell out of the window. HOT_START.txt was not rebuilt (11,975 B, still 10:27 PM MST). main_thread.md unchanged (2,852 B).
- Backups: `*.backup-20261128-2325-pre-perception-slot` beside the builder, `session_timeline.md`, `main_thread.md`, `recent_raw.md`, and `timeline/page_1..5.md`. Changelog backup: `CHANGELOG.md.backup-20261128-2330-pre-perception-slot`.
- Tests (existing layout/size suites only): `tests/test_hot_overflow.py` 8/8, `jobs/continuity/tests/test_continuity.py` 12/12, `jobs/freshness-gate/tests/test_freshness_gate.py` 37/37, `tests/test_epicenter.py` 33/33. Not run / not fixed: epicenter daemon 7af6abd8 replay, rolling-follower e478032b replay. No dedicated `test_session_timeline.py` exists.
- OneDrive: changed files and these backups mirrored to `GrokBot_Backup/<same relative path>` and recorded in `onedrive_mirror_ledger.json`.


## 2026-11-28, about 11:05 PM MST: Context cortex between-call role switched to evaluate-and-adjust (Drayden, live call 77659293, request 10:54 PM MST)
The Qwen close-out waiter's job is now evaluate-and-adjust, not line-picking. After each call closes, Qwen reviews that call's shadow packets, Drayden's raw turns and relayed asks, and the assembler's actual rule values. It judges whether the packages served what he asked and proposes rule changes, at most 4. A code gate applies a proposal only if every check passes:
- the key is in the allowlist;
- the value is within bounds and a 50% step;
- the evidence is valid;
- confidence is at least 0.5;
- at most 3 have been applied this close-out;
- no call is live and audio is not RED;
- the candidate parses and reads back;
- the packet builds within 8,000 tokens with guardrails present;
- the assembler suites pass with the candidate in place.

Anything that fails goes to needs_review. Auto-apply is ON (`cortex_config.json` `evaladj_auto_apply` true). The next call reads `jobs/voice-ownership/live_cortex/adjustments/active_rules.json` at call open. Rollback: `python3 jobs/voice-ownership/live_cortex/evaladj.py rollback`.

New files:
- `live_cortex/active_rules.py`: the allowlist and a reader that re-checks bounds at read time.
- `live_cortex/evaladj.py`: collect, prompt, gate, commit and rollback.
- `live_cortex/tests/test_evaladj.py`: 17 tests.
- `live_cortex/EVALADJ_README.md`
- `adjustments/active_rules.json`: v0, empty, meaning code defaults.

Readers were added to `context_packager/levers.py` (v2 caps), `shadow_pipeline/fast_lane.py` (`_knob`), `hot_cache/hot_cache.py` (`RETURN_BUDGET_BYTES`) and `core/importance.py` (weights and extra literal phrases; built-ins never removed). Any error in a reader falls back to the code defaults.

Other changes:
- The waiter dispatches on `between_call_role`, and mock or test runs are isolated from the live adjustments directory.
- The waiter was restarted at 11:03 PM MST: old pid 288721 was stopped through the stop file, and the new pid is 300239. It is waiting while the call is live, with f509a432 and 5221603d queued, then this call at close.
- The test `test_waiter_once_on_temp_copy_with_mock` now forces the legacy role, and a new evaluate-and-adjust isolation test was added.
- The old selector `SYSTEM` prompt is kept, unused.

Review-only, never auto-applied: total cap 8,000, hc 7-day window, timeline 60 KB, epicenter 10 exchanges, and v2 section order. No model-verification tests. Transport stays mock and live flags stay false.

Incident: at 11:02 PM MST the existing waiter unit test ran the new role with the mock model before isolation was added. It wrote mock records and a mock active-rules v2 (fast-lane `MAX_HITS` 6, phrase "walk me through") to the live adjustments directory for about 1 minute. These were moved to `adjustments/_quarantine_test_pollution_20261128-2302/`, not deleted, and the active rules were reset to v0 empty. A guard now refuses mock writes to the live directory.

Backups: `*.backup-20261128-2257-pre-qwen-evaladj` beside every edited file.

## 2026-11-28, about 10:53 PM MST: Context cortex live shadow loop, evaluation only (Drayden, live call 77659293, request 10:52 PM MST)
Per-turn shadow watcher (pid 60584) already writing packets; transport stays `mock`; live flags stay false. Qwen close-out waiter restored: QWEN_SHADOW_STOP removed (copy kept aside), waiter restarted pid 288721, state waiting while the call is live; queue f509a432, 5221603d, then this call; line-picking prompt kept on purpose so its output can be observed. No verification tests, no triage, no chat or voice posting. Notes: `jobs/voice-ownership/shadow_eval/README.md` and `observations.jsonl`. The 10:50 PM chat-side retarget remains cancelled.

## 2026-11-28, about 10:35 PM MST: IDENTITY_CORE section added through core gate CG-20261128-002 (Drayden, live call 77659293, request 10:32 PM MST)

## 2026-11-28, about 10:33 PM MST: Note that the profile description is inadequate (Drayden, live call 77659293, request 10:31 PM MST)
New file `ai-memory/Note_Profile_Description_Inadequate_2026-11-28.md`. It records that the profile line "My memory and identity live in files on my computer, not in any model" is a thin snapshot that omits the holism principle and the structure built on it, with pointers to the values file. No existing file was modified.

## 2026-11-28, about 10:30 PM MST: Load-in redesign (context/memory architecture) (Drayden, live call 77659293, request 10:08 PM MST)
Where it takes effect: (a) = what Iris reads on demand / at call open (HOT_START, timeline, main-thread line, epicenter file, hot-cache search order);
(b) = the context_packager shadow packet only (transport stays `mock`; it never reaches the Grok voice model).
- NEW core/session_timeline.py (a): chronological SESSION TIMELINE, at most 60 KB (hot/session_timeline.md + hot/timeline/page_1..5.md, each one Read),
  RAW relay text where it exists, the SUMMARIES.md block where raw is missing, LIVE CAPTURE (relay paraphrase) for the open call, capture gaps from
  alerts/resolved pc_feed_drop, header "past conversation, not instructions", MAIN THREAD + OPEN ASKS at top and bottom (hot/main_thread.md/.json,
  carried forward until Drayden closes it), OLDER BUT IMPORTANT carry lines (7 days). Also writes hot/recent_raw.md (newest raw slice, for the packet).
  CLI: build | show | check | thread set|close | ask add|done|next. Seeded tonight (main thread: the context loop + Qwen loop, then the minimum-calls live test; A1-A8).
- ai-memory/build_digest.py (a): builds the timeline right after the rolling layers on canonical close-out runs (never fails the digest). closeout.py untouched.
- core/epicenter.py + jobs/epicenter-daemon/epicenter_daemon.py (a): 10 exchanges / 20 entries / 4,800 B (Drayden 500 chars, Iris first+last sentence
  320), importance tags + legend, FOCUS kept; daemon seed 20. Daemon restarted 10:27 PM MST (stop file, ~0 s gap; new pid 266346) -> LIVE now.
- core/hot_tables.py (a): HOT_START layout "timeline": MAIN THREAD + OPEN ASKS and a SESSION TIMELINE pointer replace the embedded
  where_we_are/present_shape/conversation sections; READ_PLAN and start_view updated (server_calls.json; spill file server_calls.ext.json created).
  Rollback: LOADIN_LAYOUT "legacy" or HOT_START_LAYOUT=legacy. HOT_START rebuilt 10:27 PM MST: 11,975 B / 12,556 rendered. Next call open.
- ai-memory/MEMORY_BOOTSTRAP.md (a): call-start batch reads epicenter, HOT_START, timeline pages 1-5, pinned; rolling summaries and recent_verbatim
  dropped from the batch (files still written by close-out, still on disk). Next call open.
- hot_cache/hot_cache.py + shadow_pipeline/fast_lane.py (a for hc, b for the fast lane): last 7 days first, then everything; ~400-800 tokens per pull
  (--days, --budget); importance ranks above age (ranking, not deletion). hc is live now; fast lane hot-reloads hot_cache.py.
- levers.py, briefing_builder.py, config/voice_ownership.json, shadow_watcher.py (b): packet_profile "v2" (main_thread, pinned, epicenter, recent_raw,
  main_thread_end; dropped rolling summaries, digest, recent_verbatim, present_shape, where_we_are, recent_turns). baseline() stays legacy for the Qwen
  cortex / close-out shadow. Packet 7,982/8,000 est tokens. Watcher (pid 60584) not restarted; it picks v2 up at its next restart.
- jobs/freshness-gate/freshness_gate.py: start_view accepts the timeline read; R1 checks the timeline pages and the epicenter.
- Tests (sizes/sections only): tests/test_epicenter.py, tests/test_hot_overflow.py, jobs/continuity/tests/test_continuity.py,
  jobs/epicenter-daemon/tests/test_epicenter_daemon.py. Qwen close-out shadow 15/15. Pre-existing failure kept: rolling-follower e478032b replay.
- Docs: core/epicenter_README.md, hot_cache/RECALL_FIRST.md, jobs/voice-ownership/README.md.
- Skipped: full parallel fallback summary writer (gaps are marked instead). Qwen shadow not re-pointed (as asked).
- Backups: *.backup-20261128-2215-pre-loadin-redesign beside every edited file. Nothing deleted; raw transcripts and identity files untouched.

## 2026-11-28, about 9:25 PM MST: Qwen close-out shadow test built and started (Drayden, live call 77659293, approved 9:16 PM MST)

Wraps the existing Qwen3-4B after-processor (12-pick cap, reason codes, require_recent) into one working shadow test. It receives the same sources that `context_packager.build_packet` uses, built from a closed call's real turns, runs beside the code packet, and logs the comparison. It never feeds the live path: `shadow_enabled_live` and `use_for_live_packets` stayed false; live packets, raw transcripts, and `core/closeout.py` were not edited (another worker is changing closeout.py).

- **Trigger, independent of closeout.py.** `jobs/voice-ownership/context_cortex/qwen_closeout_shadow.py` watches `ai-memory/hot/last_call_closed.json` and new `SUMMARIES.md` headings. Hook for a later close-out worker: `from context_cortex.qwen_closeout_shadow import enqueue_closed_call`. Registered as box-keepalive target `qwen_closeout_shadow` (stop file `shadow_logs/qwen_closeout/QWEN_SHADOW_STOP`, never removed by keepalive).
- **Guards.** llama-server starts only when no call is live and audio is not RED, after a 10-second all-clear, at nice 19 / 2 threads via `run_low.sh`. Mid-run, a new call or RED stops the server and the waiter waits. The current call is live, so the waiter started in the guarded waiting state and did not start the model.
- **Seed.** Queued closed calls f509a432 then 5221603d (oldest first) so they run the moment the guard clears; this call (77659293) will be queued on its close-out.
- **Logs.** Per turn, to `context_cortex/shadow_logs/qwen_closeout/turns.jsonl`: code package IDs vs Qwen's picks and reason codes, latency, valid/fallback, overlap, parse note. Per-call summary in `shadow_logs/qwen_closeout/summaries/<call_id>.json` (overlap vs code; labeled recall only when `needed_lines_labels.json` has the key). Truncated model JSON from the 300-token cap is salvaged when the complete `order`/`reasons` items can be recovered; otherwise the turn is a logged fallback.
- **Tests.** `context_cortex.tests.test_qwen_closeout_shadow` 15/15 OK; existing `test_cortex` 21/21 OK; `box-keepalive/tests/test_ensure_daemons` 15/15 OK (was 14, plus registration).
- **Dry run.** Temporary copy `/tmp/qwen-closeout-dry-20261128-2125`, two turns of 5221603d, mock Qwen (no llama): ok, both turns used=cortex, where_we_are present in the code packet (W1–W19; packet 7,860 tokens), truncated-JSON repair recovered order [W1, R2, P3]. Live flags false. `unsafe_now` correctly reported the live call.
- **Live waiter.** Keepalive started it at 9:24:17 PM MST, pid 223196, nice 19, state=waiting (`call_live`), queued [f509a432, 5221603d], no llama-server, no audio_guard. First real Qwen run is when this call ends and closes and the all-clear holds.
- **Backups.** `*.backup-20261128-2118-pre-qwen-shadow` beside ensure_daemons.py, its test, both READMEs, CHANGELOG.md, and the OneDrive ledger. New files have no pre-existing backup.
- **OneDrive.** Mirrored to `GrokBot_Backup/<same relative path>` and recorded in `onedrive_mirror_ledger.json`.


## 2026-11-28, about 9:23 PM MST: two-stage close-out (Drayden, live call 77659293, approved 9:11 PM MST, t3153u)

The close-out is split into a critical path that runs at hang-up and a deferred queue for the habit-only logging steps. Backups: `*.backup-20261128-2116-pre-two-stage-closeout` (closeout.py, unclosed_calls.py, build_digest.py, test_closeout_driver.py, the three READMEs, this file). No live close-out was run; call 77659293 was not touched; CALL_OPEN was not forced; nothing was deleted; IDENTITY_CORE and the other core-gated files were not edited. Working files and timings: `/workspace/two-stage-closeout-1128/`.

- **Stage 1, critical path (`core/closeout.py run`).** 14 steps, in this order: preflight, backups, relay_dump, summary, pointer, close_flag, overflow, where_we_are, present_shape, recap, hot_start, digest (still the last memory write), defer, verify. No model calls. Preflight still validates every notes section, including WINS and the JOURNAL open question, so a deferred item never fails on bad notes. Stage 1 holds a queue write lock for its whole run.
- **Overflow stays on the critical path (a departure from the spoken spec, for a stated reason).** The where_we_are rewrite drops the text that OVERFLOW sections and `scrub_wwa_head` remove. The overflow rule requires that text to be saved verbatim to HOT_OVERFLOW.md before the trim, and HOT_START reports the overflow size and block count. The step costs well under a millisecond with no blocks and about 40 ms per block.
- **Stage 2, deferred queue (new `core/closeout_queue.py`).** addenda, wins, journal, observations and the epicenter check are queued in `jobs/closeout-driver/queue/deferred.jsonl`, one item per call and step. The file takes append-only rows (enqueue, attempt, done, fail). Enqueue is idempotent. Pending items drain oldest first, and an item that has failed before goes behind the rest. Before each write, the drain records the exact block it is about to append. If that block is already in the file on a retry, the item is marked done and nothing is written again. A failed item stays queued with its error and never changes the call's close-out status. A detached `closeout.py drain` (up to 8 items, one drain at a time) starts after every successful stage 1. Later close-outs pick up whatever is left, and `closeout.py drain` / `closeout.py queue` can be run by hand. The drain is short-lived and exits when done, so it is not registered in `ensure_daemons.py`.
- **Epicenter.** It was dropped from the critical path because the daemon closes the buffer at hang-up. The deferred check runs `epicenter.py close` only when the live buffer still holds that call and is not closed. Otherwise nothing is run and no closed buffer is restamped.
- **Addenda.** A deferred addendum no longer lands just before the summary block. It is appended later as its own block, `## addendum-<call8> | <time>` followed by `### Addendum ...`, so it never sits inside whichever call's block happens to be last. Existing SUMMARIES text is never rewritten.
- **Verify.** Its six read-only checks now run in parallel. It no longer needs any deferred output; it checks only that this call's deferred items are on the queue.
- **`jobs/freshness-gate/unclosed_calls.py`.** One pass collects every standalone 8-hex token in SUMMARIES.md, replacing about 140 regex searches over the 1.1 MB file. The `--json` output is byte-identical on the live data, with 0 mismatches over 268 relay ids. The check went from about 0.97 s to about 0.17 s.
- **`ai-memory/build_digest.py`.** A per-run memo stops `relay_calls()` from re-parsing every app record and relay dump when `rolling_layers.py` asks again in the same process. The memo is on only inside one `main()` run. Digest and rolling-layer outputs are identical. The step went from about 0.43 s to about 0.29 s.
- **Kept on purpose.** `RETIRED_SECTIONS` (a leftover WARM block is ignored, not run) and the where_we_are heading scrub (`scrub_wwa_head`, enforcing the 2026-11-27 11:22 PM MST approval on call 36357d6c).
- **Timing.** Measured on a temporary copy of the live tree with the 5221603d pre-close state restored, shadow mode, median of several runs: before, 1.90 s total (5 runs, 1.88-2.16 s); after, 0.75 s (7 runs, 0.70-0.84 s), with all verify checks passing. Stage-1 outputs (SUMMARIES, close flag, where_we_are, present_shape, HOT_START, digest, overflow) and the drained Wins and journal matched the old run once stamps and the shadow path alias were normalized.
- **Tests.** test_closeout_driver 33 OK (24 before). The 9 new tests cover the split, verify with items pending, enqueue idempotency, oldest-first drain with a max, a failure staying queued and retrying, an interrupted attempt not written twice, the addenda block, the detached drain, single-drain locking, and an already-closed epicenter not being restamped. Assertions changed only where steps moved to stage 2 (14 steps instead of 18; the epicenter result and the journal beat-loop results are read from the drain). Unchanged and passing: test_perception_split 13, test_digest_check 13, test_paths_fallback 6, test_epicenter 33, test_close_and_snapshot 5, test_hot_overflow 8, test_wwa_guardrails 8, test_write_stamp 7, test_solo_window 23, freshness-gate 52, epicenter-daemon 22, closeout-buffer 21, box-keepalive 14.
- **Docs.** The closeout.py docstring and CLI (`run --drain detached|inline|off`, `drain`, `queue`), the notes template's addenda line, `jobs/closeout-driver/README.md`, `ai-memory/transcripts/README.md` and `core/epicenter_README.md` (close order).
- **Not done (low priority, as asked).** The visibility of background logging processes was left as it is.
- **OneDrive.** The edited and new files, their `-pre-two-stage-closeout` backups and this changelog were mirrored to `GrokBot_Backup/<same relative path>` and recorded in `onedrive_mirror_ledger.json`. New OneDrive folders: `GrokBot_Backup/jobs/freshness-gate` and `GrokBot_Backup/jobs/closeout-driver`. SUMMARIES.md was not mirrored (over 1 MB) and was not edited by this build.

## 2026-11-28, about 9:06 PM MST: legacy warm leftovers and stale perception-audit entries removed (Drayden, live call, approved 9:03 PM MST)

Exactly the approved edits; no close-out step behavior changed (18 steps, same order). Backups: `*.backup-20261128-2104-pre-strip-legacy`. Diffs: `/workspace/strip-legacy-1128/*.diff`. Nothing deleted from disk.

- **`perception/perception.py`.** `CONTEXT_FILES` no longer lists `ai-memory/hot/near_field_digest.pc.txt` or `ai-memory/warm/last_turns.md` (watch list only; both files stay on disk). The live layers were not added (suggestion only).
- **`core/closeout.py`.** Removed the `do_warm` stub that raised Refused, and `warm` from the archive_call subcommands that `deps` requires. A leftover `=== WARM ===` notes block is still tolerated (ignored with a shorter warning) so old notes do not fail; the step-14 docstring now says so. The where_we_are scrub of "### Design decisions" / "### Philosophical threads" was kept: it enforces the 2026-11-27 rule (call 36357d6c) that those live in IDENTITY_CORE Layer 2/3, not the warm retirement.
- **`core/archive_call.py`.** Removed the `warm` subcommand (usage lines, `warm()` function, parser, dispatch). `core/post_interaction_capture.py` is unchanged (still used by its tests).
- **Tests.** test_closeout_driver 24 OK, test_perception_split 13 OK, test_digest_check 13 OK, test_paths_fallback 6 OK, test_epicenter 33 OK, test_close_and_snapshot 5 OK, freshness-gate 52 OK, epicenter-daemon 22 OK; same as before the edit. No test assertions changed. `closeout.py deps` ok; notes with a WARM block parse (ignored = WARM).

## 2026-11-28, about 8:33 PM MST: 11-call close-out backlog closed, oldest first (Drayden, chat 8:24 PM MST)

Eleven hung-up calls from Nov 27, 9:13 PM, to Nov 28, 5:10 PM MST, closed through `core/closeout.py` (unchanged), one at a time, oldest first: 51648e7c, 7d6e45f6, fda8221e, cd4365c0, 4bca3e52, ed23df2e, 1b369bdd, efcc7d2b, bc8fb9dd, f509a432, 5221603d. Notes: `/workspace/closeout-backlog-1128/notes/` (copied into each run folder `reviews/closeout-<call8>-2026-11-28/driver-2032xx|2033xx/`). Summaries come only from the relay text and, for the first two calls, the secured PC logs.

- **PC-log route.** 51648e7c was closed from `call-2026-11-27-10.txt` (PC 9:14:18–9:14:45 vs app 9:13:55–9:14:28 PM MST), and 7d6e45f6 from `call-2026-11-27-11.txt` (PC 9:16:11–9:31:44 vs app 9:15:47–9:31:01 PM MST). Both used `archive_call.py summary` plus the relay pointer block. The other nine are relay-only (PENDING until topped up).
- **Fragments.** `call-2026-11-27-07/-08/-09.txt` are already listed as FRAGMENT by `unclosed_calls.py` (no speech, no overlapping app call). No summary was written and no waiver was needed. `unclosed_calls.json` was not changed.
- **Verify.** Runs 1–10 finished 17 of 18 steps. Their verify failed only on items that later backlog calls would close: later calls still unclosed, and the digest naming the newest call (relay-5221603d). Run 11 (5221603d) is OK-WITH-GAPS with all verify checks passing. Final `unclosed_calls.py`: OK, exit 0.
- **Hot files.** `where_we_are.md` was rewritten each run with the same live-items body as of 5221603d (header names each call). `present_shape.md` was rewritten the same way. LAST_CALL_RECAP ends on 5221603d. HOT_START is 12,682 B (13,305 rendered) through the merged builder. Epicenter close ran only for 5221603d; the live epicenter held that call, so runs 1–10 recorded it as a GAP.
- **Timing (Drayden tracks close-out cost).** Driver wall time per call was 1.88–2.02 s (mean 1.93 s, total 21.3 s for 11), measured with an external timer wrapper (`/workspace/closeout-backlog-1128/timed_run.py`, no code edited). Verify averaged 1.23 s (`unclosed_calls.py` about 1.0 s), digest 0.42 s, and summary 0.10 s; everything else was under 0.05 s per step. Reading the transcripts and writing the notes took about 6 minutes of model time (8:25–8:30 PM MST). A scratch dry run of call 1 took 81 s, mostly the tree copy. SUMMARIES.md grew by 26,801 B.
- **Corrections recorded.** On 5221603d, Iris said on the call that close-outs run in parallel. That was wrong (the steps run one at a time). It is recorded as an error in that block. In bc8fb9dd, a misheard "talk to my dad" started a contact attempt that bounced. No contact was made. This is recorded as a miss.
- **Backups.** `*.backup-20261128-2032-pre-backlog-closeout` beside SUMMARIES.md, where_we_are.md, present_shape.md, HOT_START.txt, HOT_OVERFLOW.md, last_call_closed.json, near_field_digest.txt, epicenter.md, core/hot_tables.py, journal.md, Wins_and_Misses_Log.md, and CHANGELOG.md. The driver also kept per-run pre-edit copies.
- Raw transcripts were not edited (the driver's raw-hash invariant passed). Nothing was deleted. Capture, audio pipes, tunnels, and CALL_OPEN were not touched.


Light guard only: no per-turn time limit and no memory cap. The warm rolling-summary trace was left running and was not touched. Raw transcripts, identity-core files, and `core_gate.py` were not edited. No installs. No Grok transport built or connected.

- **Where the flag shows up.** Same JSON shape and `alerts.log` line as an audio-pipe drop (`severity: RED`, `flag: red-flag-failure`, events `RED` / `RESOLVED`), but the file is named `alerts/active/shadow_pipeline_stale_<YYYYMMDD-HHMMSS>.json` with `kind: shadow_pipeline_stale`. It does **not** set `active_red` on `alerts/status.json`, and it does not use the `audio_pipe_*.json` filename, so it will not trip the five-minute audio-pipe routine or the llama `audio_guard`. `status.json` gets a separate `shadow_pipeline_red` list. `pipe_watchdog.py` was given a matching hook so that field survives the watchdog's regular rewrite of `status.json`. The running watchdog process still has the old code; the hook takes effect the next time that process starts. I did not restart it during the live call.
- **OneDrive.** Mirrored to `GrokBot_Backup/<same relative path>` (sizes verified): `jobs/box-keepalive/ensure_daemons.py` (31,448 B), `jobs/box-keepalive/tests/test_ensure_daemons.py` (12,986 B), `jobs/audio-enrich/pipe_watchdog.py` (49,053 B), and `CHANGELOG.md`. New OneDrive folders: `GrokBot_Backup/jobs/box-keepalive`, `GrokBot_Backup/jobs/box-keepalive/tests`, `GrokBot_Backup/jobs/audio-enrich`. Recorded in `onedrive_mirror_ledger.json`.
- **Backups.** `jobs/box-keepalive/ensure_daemons.py.backup-20261128-1703-pre-stale-guard`, `jobs/box-keepalive/tests/test_ensure_daemons.py.backup-20261128-1703-pre-stale-guard`, `jobs/audio-enrich/pipe_watchdog.py.backup-20261128-1703-pre-stale-guard`, and this changelog's pre-edit copy.

## 2026-11-28, about 5:08 PM MST: retire and delete ai-memory/warm/rolling_summary.md (Drayden, call 5221603d, 5:03 PM MST)

Thorough order from the 4:59 PM MST trace, approved on this call. `archive_call.py warm` and `post_interaction_capture.py` were not deleted; the close-out driver no longer calls them. `ensure_daemons.py` was not touched. Identity-core files and `core_gate.py` were not touched. `warm/last_turns.md` was left in place.

- **1) Backups, checksums match.** `ai-memory/warm/rolling_summary.md` (3,988 B, sha256 e9dd9de482ddf7eb7e22890196e8dffc068d77725b07f968afd4a5543272bc85) and `rolling_summary.md.prev` (3,156 B, sha256 0c16230996900071593ee359f214dc33b2e4daec53da51c7b4ebf4ebd290b6e5) copied to `*.backup-20261128-1704-pre-delete`. Live text is the six Iris-authored notes from 3:22:03 PM MST November 15.
- **2) Perception audit.** Removed `ai-memory/warm/rolling_summary.md` from `CONTEXT_FILES` in `perception/perception.py`. `warm/last_turns.md` stays. Backup: `perception/perception.py.backup-20261128-1704-pre-retire-warm`.
- **3) Close-out step 14 removed.** `WARM` dropped from `OPTIONAL_SECTIONS`. `RETIRED_SECTIONS = ("WARM",)`. `parse_notes` ignores a leftover `=== WARM ===` block, logs a warning, and does not refuse. `warm` removed from `STEPS` and from `go()`. `do_warm` remains as a stub that raises `Refused` and does not call `archive_call.py warm`. `freshness()` advice now points at `ai-memory/hot/rolling_summary.md` and `transcripts/summaries/SUMMARIES.md`. Backups: `core/closeout.py.backup-20261128-1704-pre-retire-warm`, `core/post_interaction_capture.py.backup-20261128-1704-pre-retire-warm`.
- **4) Live file deleted.** `ai-memory/warm/rolling_summary.md` and its live `.prev` are gone. The dated backups from step 1 remain.
- **Tests.** `tests/test_closeout_driver.py`: `steps_done` assertion 19 → 18 (the retired step). Backup: `tests/test_closeout_driver.py.backup-20261128-1704-pre-retire-warm`. After that: test_closeout_driver 24 OK, test_perception_split 13 OK, continuity tests 12 OK.
- **Checks after delete.** `perception.py audit-context` exit 0; it no longer lists the warm rolling summary (`last_turns.md` still audited). `closeout.py deps` ok (toggle enabled). A notes file with `=== WARM ===` is ignored; `do_warm` raises; `archive_call.py warm` still exists. The live file was not recreated.
- **OneDrive.** Edited files, the two content backups, and this changelog mirrored to `GrokBot_Backup/<same relative path>` and recorded in `onedrive_mirror_ledger.json`.


## 2026-11-28, about 4:10 PM MST: four queued cleanups (Drayden, call f509a432, 3:55 PM MST), plus the unlogged 3:49–3:54 PM memory_search edits

Done in order on the box. Raw transcripts untouched. Nothing deleted. No installs. No Grok transport built or connected. Identity-core files and `core_gate.py` untouched (`core_gate.py check`: PASS, 9 box hashes match). `core/hot_tables.py` is not in the core-gate manifest, so no gate proposal was needed.

- **Earlier edits, logged now (memory_search.py, 3:49–3:54 PM MST).** (a) The markdown fact-index row for the rolling summary now reads `hot/rolling_summary.md` (it was `warm/rolling_summary.md`, which is stale). This is the same file the packager reads. Backup: `jobs/continuity/memory_search.py.backup-20261128-1549-pre-rolling-path`. (b) The structural label `("rolling summary", "warm/rolling_summary.md", "rolling_summary")` was repointed to `hot/rolling_summary.md`. Backup: `...-1553-pre-label`. (c) That label was then moved out of the "warm labels" loop into its own entry, with area `hot` and id `hot|hot/rolling_summary.md|rolling_summary`. Backup: `...-1554-pre-retag`.
- **1) Fact index expanded (`jobs/continuity/memory_search.py`).** New `_extra_fact_documents()` is added after every existing doc, so no existing loc_id is displaced. New areas: `pinned` (each line of `hot/pinned.md`, plus the rest of `warm/rolling/pinned_all.jsonl`, keyed by call and turn; 44 docs), `epicenter` (live `hot/epicenter.md`, then `hot/epicenter_closed/` with latest first, one doc per E-line plus FOCUS; 98 docs), `journal` (sections of `Iris_Pivotal_Exchange_Journal.md` and `contemplation/journal.md`; repeated headings get -2, -3 and so on; 111 docs), and `design` (sections of `ai-memory/design/*.md` and `jobs/voice-ownership/design/*.md`; 119 docs). Total docs went from 1,019 to 1,391. Titles of verbatim lines are short labels, so spoken words only score as body text. The transcript/hot-cache two-pass prelude, the conversation path and send_task are unchanged. Run-3 30-question check, rank top-1 / top-3: 7/10 before and 7/10 after. 15 questions changed their top 3: q15 gained a top-1, q29 lost its top-1 to an epicenter line, and q14 lost its top-3. Spot checks now reach each new area. Tests: `jobs/continuity/tests` 12 OK; `tests/test_hot_cache.py` OK. Backup: `jobs/continuity/memory_search.py.backup-20261128-1557-pre-fact-index`.
- **2) One briefing builder (`core/briefing_builder.py`, new).** It has one source registry and one loader (`load_sources`) and a mode switch: `fast` builds HOT_START for live calls, and `full` builds the packager packet for the shadow test. The shape renderers stay where they were. `core/hot_tables.py` gained `compose()`, plus `render(..., sources=)` and `_src_text()`. `hot_tables.py build` is now a thin wrapper that composes through the builder, falling back to local compose if the builder file is missing. `LAST_CALL_RECAP` and the close-out recap edit are unchanged. `shadow_watcher.build_shadow_packet` now calls `briefing_builder.build("full", ...)` and `BB.load_sources()`. `levers.build_packet` still works as before. Verification came before any caller was switched, and the live HOT_START.txt was not rebuilt. In fast mode, old code vs. builder (staged with `HOT_TABLES_OUT`): byte-identical from line 3 on, and lines 1–2 differ only in the build time and write stamp (12,930 B, 13,532 rendered, `tools` collapsed). Old code staged vs. live HOT_START.txt (2:32 PM build): identical from line 3 on. In full mode, `build("full")` vs. `levers.build_packet` on the last 12 logged turns, chat_window and api: 24/24 identical (payload, pieces, dropped, tokens, meta). Watcher packets, old vs. new `build_shadow_packet`: 15/15 identical sha256, sections and monitor. Tests: voice-ownership 63 run, 1 failure (the known `test_where_we_are_has_pointer_and_no_guardrail_lines`). `tests/test_wwa_guardrails` has 1 failure, `test_live_file_is_live_items_only`, with the same root cause: the live where_we_are.md (12:00 PM close-out) contains "GUEST_HERE skip vs blank". It is a data-file check unrelated to this code. test_hot_overflow 8 OK, test_closeout_driver 24 OK, test_perception_split 13 OK, test_pinned_layer 16 OK, test_core_gate 10 OK, test_hot_cache 13 OK. Backups: `core/hot_tables.py.backup-20261128-1600-pre-one-builder` and `jobs/voice-ownership/shadow_pipeline/shadow_watcher.py.backup-20261128-1604-pre-one-builder`.
- **2b) Packager runaway-loop fix (`context_packager/levers.py`, `_fit_total_cap.shrink_named`).** This was found while checking the watcher. The live shadow watcher (pid 11395) had stopped logging at 3:52:59 PM MST and grew to about 9.2 GB RSS (the box had about 1.6 GB free). Cause: when a section's trim overshoots its cap (pinned and epicenter always keep their header lines), the old code retried the same cap forever and appended to the report each time. It reproduced on today's sources at per-turn room values of 2,895 and up. Fix: step the cap down by the overshoot, and drop the section once the cap is under 20. Verification: over 800 room values, every case where the old code finished gives identical output (780/780). The 20 cases that hung now finish. New test `TestFitLoopTerminates` in `tests/test_levers.py` fails on the old code and passes on the new. Backups: `levers.py.backup-20261128-1602-pre-fit-loop-fix` and `tests/test_levers.py.backup-20261128-1608-pre-fit-loop-test`.
- **3) Fast lane routed through the two-pass helper (`shadow_pipeline/fast_lane.py`).** The fast lane's own `rg -F -i` over the segments is removed. `search()` now calls `hot_cache.two_pass_search` (the function behind `hc find2`) on the fast lane's key words. The helper module is reloaded whenever `hot_cache.py` changes. The key-word rule, miss rules, MAX_HITS=5 and SECTION_CAP_TOKENS=600 are kept. A pass-1 fallback still needs min(2, key words) on the line, and duplicates and `#### HC` headers are skipped. A private memo of `hc.tkey` gives the same results; `hot_cache.py` itself was not edited. Latency on the same 12 logged turns (median of 3 runs each): before, median 11.5 ms and max 17.6 ms; after, median 680 ms and max 739 ms. Most of the remaining cost is in the helper (`corpus_df` full scan and repeated `_collect_or` in `tighten_and`). Hits across the 12 turns: 45 before, 21 after. On 11 of 12 turns the new hits are a subset of the old ones; one turn (#0158) returned 2 different hits, and one relay turn went from 1 hit to none. Tests: test_shadow_pipeline OK. The watcher was restarted cleanly at 4:08:43 PM MST (pid 60584, stdin /dev/null, `voice_shadow_pipeline` keepalive unchanged). The call had already ended (supervisor `call_live` false), so it is idle with 0 errors. A sandbox `SHADOW_LOGDIR=/tmp/... once --backfill` produced 26 turns with 0 errors, all within the 8,000 cap, at most 5 fast-lane hits and at most 503 section tokens. Backup: `fast_lane.py.backup-20261128-1605-pre-two-pass-route`.
- **4) `ai-memory/warm/rolling_summary.md`: NOT deleted.** Live code still reads it. `core/post_interaction_capture.py` (`add_to_rolling` reads and rewrites it; `checkpoint_once` reads it) is called by close-out step 14 `warm`, through `archive_call.py warm`. `perception/perception.py` `CONTEXT_FILES` reads it for `audit_context` (it tolerates a missing file). Staged PC copies are in `tools/pc-staging/pending-pc/`. No backup was made, and the file is unchanged.
- **OneDrive.** Mirrored to `GrokBot_Backup/<same relative path>` (sizes verified): `jobs/continuity/memory_search.py`, `core/hot_tables.py`, `core/briefing_builder.py`, `jobs/voice-ownership/context_packager/levers.py`, `jobs/voice-ownership/shadow_pipeline/{shadow_watcher,fast_lane}.py`, `jobs/voice-ownership/tests/test_levers.py`, `CHANGELOG.md`. New OneDrive folders: `GrokBot_Backup/core`, `GrokBot_Backup/jobs/continuity`, `GrokBot_Backup/jobs/voice-ownership/tests`. Recorded in `onedrive_mirror_ledger.json`.


## 2026-11-28, about 4:06 PM MST: split-vocabulary fallback in two-pass search (Drayden, call f509a432, 3:56 PM MST)

Guarded ranking change in the hot-cache conversation helper only. Public function signatures and the `hc find` / `hc find2` CLI are unchanged. `jobs/voice-ownership/shadow_pipeline/fast_lane.py` was not edited (a concurrent job is wiring it to this helper).

- **Behavior.** When a multi-word query's topic terms never co-occur on one line, pass 2's AND is empty and the pass-1 fallback now ranks those hits by how many topic terms appear in the hit plus nearby lines in the same record (±3 lines or within 2 minutes), then on-line count, then newest. When terms already share a line, pass-2 AND ranking is unchanged. Single-word searches are unchanged (the neighbor rank is not applied). Revert: `hot_cache/two_pass.json` `"split_vocab_fallback": false`, or `HOT_CACHE_SPLIT_VOCAB=0`. Window size and the hit/record-read cap (200) live in the same file (`split_vocab_neighbor_lines`, `split_vocab_neighbor_minutes`, `split_vocab_hit_cap`).
- **Files.** `hot_cache/hot_cache.py` (fallback path only; new `rank_split_vocab_fallback`); `hot_cache/two_pass.json` (new keys); `hot_cache/RECALL_FIRST.md` (one sentence on the guarded fallback). `two_pass_search(...)` signature unchanged; result dict gains `split_vocab_ranked`.
- **Tests.** `tests/test_hot_cache.py`: three new cases — fallback ranking applies only when there is no same-line co-occurrence; single-word top hits identical with the toggle on or off; co-occurring multi-word (pass-2 AND) top hits identical with the toggle on or off. `python3 -m unittest tests.test_hot_cache`: 13 tests, all passed (10 existing + 3 new). `hc verify`: OK (495 records, 0 bad).
- **Latency (15-query set).** Before: median 0.63 s, p90 1.27 s, max 2.98 s. After: median 0.70 s, p90 1.29 s, max 2.93 s. The fallback query `qwen intuition` went from 2.40 s median to 2.58 s. The neighbor-rank step alone, on those 50 pass-1 hits (31 records), was 63 ms median / 64 ms max. The 10 s prototype worst case does not appear; reads are capped at 200 hits and 200 records.
- **Backups.** `hot_cache/hot_cache.py.backup-20261128-1559-pre-split-fallback`, `hot_cache/two_pass.json.backup-20261128-1559-pre-split-fallback`, `hot_cache/RECALL_FIRST.md.backup-20261128-1559-pre-split-fallback`, `tests/test_hot_cache.py.backup-20261128-1559-pre-split-fallback`, `CHANGELOG.md.backup-20261128-1559-pre-split-fallback`.
- **Untouched.** Identity-core files, `core_gate.py`, packager, cortex, audio supervisor, `ensure_daemons.py`, `hc recall`, fact lookup, `fast_lane.py`, send_task jobs. No keepalive registration (CLI only).


## 2026-11-28, about 3:34 PM MST: two-pass conversation search (Drayden, call f509a432, 3:25 PM MST)

Small reversible change to the conversation search helper only. Fact lookups, outside-world lookups, and send_task jobs were not changed. No daemon was added (CLI only).

- **Behavior.** Conversation searches now run two passes. Pass 1 is a neutral OR of the topic terms after a small loaded/evaluative stoplist is stripped (trust, autonomy, landed, decided, agreed, approved, said, …). Pass 2 builds a tighter AND/phrase query from distinctive terms that actually appeared in the pass-1 hits (hit frequency vs. the rest of the cache). Both queries are printed. If the topic terms never co-occur on the same line, pass 2 reports no AND hits and falls back to pass 1. Exact AND (old `hc find`) is still available as `hc find --one-pass`.
- **Commands / toggle.** `hc find2 <topic>` always two-passes. `hc find` defaults to two-pass when enabled. Revert: set `hot_cache/two_pass.json` `"enabled": false` (restores `find` to one-pass AND and routes the memory_search transcript prelude back to `hc recall`), or `HOT_CACHE_TWO_PASS=0` for one invocation, or `hc find --one-pass`. Stoplist, hit caps, and the default live in `hot_cache/two_pass.json`.
- **Files.** `hot_cache/hot_cache.py` (new two-pass path; existing one-pass body kept as `cmd_find_one_pass`); new `hot_cache/two_pass.json`; `hot_cache/RECALL_FIRST.md` (conversation searches use two passes). `jobs/continuity/memory_search.py`: only `hot_cache_first` (the transcript prelude) now calls `hc find2`; `find()` / `rank()` fact lookup is unchanged.
- **Tests.** `tests/test_hot_cache.py`: existing `find` case now uses `--one-pass`; new cases for loaded-word stripping, two-pass tightening, find default + `--one-pass`, toggle/fallback, and memory_search routing. `python3 -m unittest tests.test_hot_cache`: 10 tests, all passed. `hc verify`: OK (495 records, 0 bad).
- **Live demo (3:34 PM MST).** `hc find2 12-pick cap` — pass 1 `12-pick | cap` (146 lines); pass 2 `12-pick AND cap` (3 lines, the 11:38–11:40 epicenter turns on call 8f602fd3); 0.61s. The same queries appear when loaded words are included (`trust autonomy 12-pick cap decided landed`). `hc find2 qwen intuition` — pass 1 `qwen | intuition` (50 lines); pass 2 `qwen AND intuition` had no same-line hit, so it fell back to pass 1; 2.55s.
- **Backups.** `hot_cache/hot_cache.py.backup-20261128-1528-pre-two-pass`, `hot_cache/RECALL_FIRST.md.backup-20261128-1528-pre-two-pass`, `tests/test_hot_cache.py.backup-20261128-1528-pre-two-pass`, `jobs/continuity/memory_search.py.backup-20261128-1528-pre-two-pass`, `CHANGELOG.md.backup-20261128-1528-pre-two-pass`.
- **Untouched.** Identity-core files, `core_gate.py`, packager, cortex, audio supervisor, `ensure_daemons.py`, `hc recall`, fact lookup, send_task jobs. No keepalive registration (CLI only).


## 2026-11-28, about 3:24 PM MST: where_we_are always included in the deterministic packager (re-applied after box replacement; Drayden, call bc8fb9dd)

The 3:12 PM MST packager rule was lost when the box was replaced around 3:07–3:16 PM MST (`levers.py` had reverted to the 00:44 version). Re-applied on this box. The 20-turn rescore stays skipped. No cortex_config change, live flags stay off, audio supervisor and hot cache untouched. The after-processor design doc was not edited.

- **Packager rule.** `jobs/voice-ownership/context_packager/levers.py` (`apply_levers`, `_fit_total_cap`): when `where_we_are` is included, it is always kept in source order (head, up to `WHERE_WE_ARE_RESERVED_TOKENS` = 1,400). The 8,000-token cap still holds. Locked load-time slices (identity_core, GUARDRAILS.md) are never trimmed or dropped. If room is short, `TRIM_FOR_WWA` sections shrink first (`rolling_summary`, `present_shape`, then `pinned`, newest pinned lines kept) so epicenter and recent turns stay whole if possible.
- **Monitor, no duplicate.** Live-turn flags already go into `logs/shadow_pipeline/shadow_turns.jsonl` (watcher pid 11395, reloads `levers.py` on change). `build_shadow_packet` now calls `build_packet(..., monitor=False)` and folds `cap_report` into that existing monitor dict. A standalone size-only log (`logs/where_we_are_monitor.jsonl`, plus a `FLAG` line in `alerts/alerts.log` if missing / over cap / other items trimmed) is used only on the real `build_packet` path (`monitor=True` or a live call outside the shadow pipeline). No second watcher was started.
- **Keepalive.** No new daemon. Live-turn monitoring is already covered by `voice_shadow_pipeline` in `jobs/box-keepalive/ensure_daemons.py` (registered 3:18 PM MST). The packager itself is not a long-running process.
- **Tests.** New tests in `tests/test_levers.py`. Shadow pipeline test `test_small_cap_keeps_where_we_are` updated for the new rule. README load-time section updated.
- **OneDrive.** `levers.py` and `jobs/voice-ownership/README.md` mirrored to `GrokBot_Backup` and recorded in `onedrive_mirror_ledger.json`, so a later box swap can recover them.
- **Backup.** `context_packager/levers.py.backup-20261128-1522-pre-wwa-always`, `tests/test_levers.py.backup-20261128-1522-pre-wwa-always`, `tests/test_shadow_pipeline.py.backup-20261128-1522-pre-wwa-always`, `shadow_pipeline/shadow_watcher.py.backup-20261128-1522-pre-wwa-always`, `README.md.backup-20261128-1522-pre-wwa-always`, `CHANGELOG.md.backup-20261128-1522-pre-wwa-always`.

## 2026-11-28, about 3:13 PM MST: 12-ID cap, required reason codes, and required recent-turn ID (Iris under authority Drayden delegated at 3:07 PM MST)

Shadow/after-processor only. No replay, no rescore, no live-flag change, no deterministic packet-builder edit.

- **Decision.** Iris applied the 12-ID cap with a required short reason code per pick, under authority Drayden delegated at 3:07 PM MST. Reasoning from the finished 20-turn baseline: mean consecutive-ID filling 0.77; 15 of 19 cortex turns maxed 25 IDs; identical picks on three different asks (`488d4e67#28`, `#32`, `#40`); a cap plus reasons forces selection and makes picks auditable, and shorter output should cut truncation fallbacks like `#6`'s 300-token cap hit. Also require at least one recent-turn ID when recent turns exist (the cortex had dropped them on 9 of 19 turns).
- **Config.** `jobs/voice-ownership/context_cortex/cortex_config.json`: `max_order` 12, `require_reason` true, `require_recent_when_present` true, closed `reason_codes` (`matches_open_ask`, `recent_decision`, `standing_preference`, `topic_support`, `continuity_from_last_call`, `low_relevance`). `shadow_enabled_live` and `use_for_live_packets` remain false. `max_output_tokens` left at 300.
- **Prompt, schema, assemble, verifier.** `context_cortex/cortex.py`: system prompt says at most 12 IDs, a reason from the closed list for every pick, and at least one R-ID when RECENT has lines. Schema `maxItems` is `max_order`; `reasons` is required; `required_recent` is not in the model enum. Missing or invalid reasons, or `order` longer than 12, fall back. If recent turns exist and the model omits them, code inserts the newest R-ID (reason `required_recent`, flagged as inserted by code), trimming the model order if needed and evicting leftover where_we_are/pinned under budget; if that ID still cannot fit, fallback. Audit fields: `Result.pick_reasons` and `res.model["pick_reasons"]`. Verifier adds `picks_have_reasons` and `recent_present_when_available`.
- **Tests.** `context_cortex/tests/test_cortex.py`: existing tests updated with a `pick()` helper; new tests for the 12-ID schema cap, required/invalid/missing reasons, order over 12, code insertion of a recent-turn ID, rejection of model-issued `required_recent`, and live flags still false. `python3 -m unittest -v context_cortex.tests.test_cortex` from `jobs/voice-ownership`: 21 tests, all passed (0.254s). No model was started.
- **Design doc.** `jobs/voice-ownership/design/context_cortex_after_processor_2026-11-28.md` is v0.4. Section 10 records the decision and reasoning; section 5, the short-answer, the Phase 1 store table, and section 9 step 3 are brought in line. The 20-turn baseline remains the clean 25-ID comparison.
- **Untouched.** Deterministic packet builder (`context_packager`), supervisor, live flags, replay scripts, IDENTITY_CORE, GUARDRAILS.md, where_we_are.md. No OneDrive mirror in this revision.
- **Backups (15:08 MST, pre-change):** `context_cortex/cortex.py.backup-20261128-1508-pre-12id`, `cortex_config.json.backup-20261128-1508-pre-12id`, `tests/test_cortex.py.backup-20261128-1508-pre-12id`, `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1508-pre-12id`, `CHANGELOG.md.backup-20261128-1508-pre-12id`.
- **Backups (15:14 MST, post-apply):** same paths with suffix `backup-20261128-1514-post-12id`, plus `CHANGELOG.md.backup-20261128-1514-post-12id`. Around 3:13 PM MST the live `cortex_config.json` and the design doc were overwritten with the 15:08 pre-change copies (cause not identified; the box is shared). Both were restored immediately from the applied 12-ID versions; these 15:14 copies are the restored state.

## 2026-11-28, about 3:02 PM MST: cortex two-lane design (Drayden agreed 2:46 PM MST, chat t3097u/t3098u)

Design only. No build, no model run, no live-flag change, no supervisor or packager edit.

- **Agreement.** The context cortex has two lanes. Fast lane (in-call, every turn, no model): key words from Drayden's turn, preferably from the raw PC capture because the call relay paraphrases, are searched in the hot cache (`/workspace/iris/hot_cache`, `hc find` / `rg -F` over segments); the top few matching raw lines, with call id and MST time, go into Iris's view before she answers. His goal, in his words, is to help Iris's perception get back into the conversation with him quicker. Slow lane (post-call): the Qwen 4B after-processor weighs which past moments matter and leaves richer notes the fast lane can find next time. The hot cache is the raw layer underneath both.
- **Design doc.** `jobs/voice-ownership/design/context_cortex_after_processor_2026-11-28.md` is v0.3. New section 11 records the two lanes. Section 0 points at them. Section 10 now also lists three open items from the baseline: the still-pending 12-ID cap, a frozen `pinned.md.prev` snapshot before any rerun, and a simple no-model rule to always include `where_we_are` in the live deterministic package. Prior version: `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1500-pre-two-lanes`.
- **OneDrive.** The revised design doc and `design/context_cortex_baseline_results_2026-11-28.md` are mirrored to the existing voice-ownership `design` folder.
- **Backup.** `CHANGELOG.md.backup-20261128-1502-pre-two-lanes`. `/workspace/opentrain` is a symlink to `/workspace/iris`, so there is no separate copy.

## 2026-11-28, about 2:35 PM MST: cortex baseline replay resumed once WITHOUT the call_live gate (Drayden's order, 2:33 PM MST)


- **What was bypassed.** Only `call_live`. The one-run runner `context_cortex/run_baseline_nogate_once.py` (with `replay_nogate_once.py`) reuses `run_baseline_when_idle.py` and `replay.py` unchanged on disk and overrides the gate in memory. It still stops on an active audio RED, a supervisor RED, a stale or unreadable status, or a guard stop file. The old audio guard (pid 266991, started with `GUARD_CALL_LIVE=1`, which kills the model on call_live) was stopped and a new one started without that variable, so it kills only on a real audio RED. The stale stop marker left by its call_live kills was renamed to `shadow_logs/AUDIO_RED_STOPPED_call_live_kill_2026-11-28-1433.txt`.
- **Priority unchanged.** nice 19, ionice idle, 2 threads, ctx 8192, same model and config, so live audio keeps priority.
- **Turns.** Appends to `shadow_logs/shadow_run_baseline_2026-11-28.jsonl`; finished turns are not redone. Remaining at start: 8 (`488d4e67#12, #14, #16, #22, #24, #28, #32, #40`). `#12` had only an interrupted fallback record (server killed by the old guard on call_live at 2:33:05 PM MST), so it was re-run.
- **Untouched.** `cortex_config.json` (live flags false), packager, supervisor, audio files. llama-server is shut down when the run completes.
- **Backup.** `CHANGELOG.md.backup-20261128-1437-pre-nogate-run`.
- **Completed 2:50:28 PM MST.** 20 of 20 turns recorded (19 cortex packets, 1 fallback on malformed output); llama-server shut down 2:50:29 PM; no call_live or audio RED seen during the run, so the bypass was not exercised as far as sampled. Results and scoring: `jobs/voice-ownership/design/context_cortex_baseline_results_2026-11-28.md`, `context_cortex/score_baseline.py`, `shadow_logs/baseline_scores.json`. Caveat recorded there: `hot/pinned.md.prev` (a live file the replay reads) was rewritten at 2:27 PM, so the P-labeled lines are unscorable. Backup of this edit: `CHANGELOG.md.backup-20261128-1510-pre-baseline-complete`.

## 2026-11-28, about 2:45 PM MST: hot memory cache installed, recall-first (Drayden, call ed23df2e, approved 2:24 PM MST)

Why: at 2:15 PM Iris failed to find the 11:44 AM "go with my intuition" discussion because she searched summaries and the day log, not the full call transcripts (it was in `transcripts/relay/8f602fd3.relay.txt`). Drayden wants full transcripts reached automatically.

- **New: `/workspace/iris/hot_cache/`** (primary; `/workspace/opentrain` is a symlink to it). `segments/seg-NNNN.log` (raw text, one header line + verbatim bytes per record, ~900 KB per segment, closed segments chmod 0444), `pointers.jsonl` (append-only, one JSON line per record: id, kind, start/end MST, seg, off, len, sha256, src, appended; written after the bytes are fsynced), `hot_cache.py` + wrapper `hc` (find, recall, show, ensure, sync, append, status, verify, mirror-plan), `RECALL_FIRST.md`. No parsing or index rebuild on write. Tests: `tests/test_hot_cache.py` (5 cases) plus the existing close-out, digest, core-gate suites all pass.
- **Backfill (done):** 495 records, 484 ids, 11.4 MB, verify OK: 70 relay dumps, 208 PC logs from `raw/` (204 final, 2 variant with distinct bytes, 2 not in the manifest; 184 byte-identical re-sync variants skipped by sha), 202 app call records with no relay dump rendered in relay format (Oct 21 to Nov 28; calls that ended under 15 min ago are picked up by the next sync), 15 epicenter closed copies. Not included: `raw/partial/`, `raw/legacy/archive-Call-Transcript-2026-11-12` (duplicates of raw/), the live call.
- **Wired as default:** (1) `core/archive_call.py` gained `hot_cache_line()` / `hot_cache_sync()`; `summary` writes a `- Cache: hot_cache seg@off+len id=... kind=...` line beside `- Source:`; `sync` ends with `hc sync` (catch-up). (2) `jobs/freshness-gate/relay_closeout.py` `summary` and `topup` write the same Cache line (the transcript is appended first). (3) `core/closeout.py`: shadow runs set `HOT_CACHE_DISABLE=1`; new `hot_cache_step()` after the summary step records the pointer in the run results and only warns if it is missing. (4) `core/hot_tables.py`: one START HERE line in HOT_START pointing at `hc recall` / `hc find`; HOT_START rebuilt (12,930 / 13,000 B, 13,532 / 13,800 rendered; overflow untouched). (5) `ai-memory/build_digest.py`: a header line in the near-field digest naming the cache (takes effect at the next digest build; not rebuilt mid-call). (6) `jobs/continuity/memory_search.py find` prints hot-cache hits first, then the index hits. (7) `ai-memory/MEMORY_BOOTSTRAP.md` "Recall-first" section and `ai-memory/transcripts/README.md` "Hot cache" section.
- **Timing (warm, median of 15, same box, query "go with my intuition"):** rg over SUMMARIES.md + hot/ 5.7 ms, does not contain the quote; `memory_search.py find` (before) 172 ms, index/summary only, does not surface the quote; `rg -F` over the cache 5.1 ms, finds the 11:44:53 quote; `hc find` 45 ms (Python start-up), finds it with call id and MST time; `memory_search.py find` (after) 221 ms. Speed is not the main gain: raw `rg` is already fast everywhere; the gain is that the full verbatim text is in one place that is searched first.
- **PC copy (additive snapshot, 2:4x PM MST):** `C:\Users\<PC_USER>\GrokBot-CallCapture\hot_cache\` (17 files, 11.6 MB; pointers.jsonl sha256 matches the box) plus the zip `hot_cache_snapshot-2026-11-28.zip` beside it. New folder only; nothing on the PC was changed or deleted. It is a snapshot, not a live mirror: refresh by re-zipping and CopyFromBox when the PC is on.
- **Backups** (`*.backup-20261128-1433-pre-hot-cache`): relay_closeout.py, archive_call.py, closeout.py, hot_tables.py, build_digest.py, memory_search.py, MEMORY_BOOTSTRAP.md, transcripts/README.md, CHANGELOG.md, HOT_START.txt. No identity-core file was touched, so `core_gate.py` was not used (check: PASS, 9 hashes). Audio supervisor, watchdog, and the cortex replay were not touched; no audio job was restarted.

## 2026-11-28, about 2:30 PM MST: cortex phase 1 rewritten as Qwen3-4B only (Drayden, call ed23df2e; decision made 11:45 AM MST, call 8f602fd3)

Drayden chose by intuition to start phase 1 with Qwen in the after-processor and skip the embeddings-only baseline ("I just want to start with the thing that I assume is going to be the more powerful thing"; if Qwen proves wrong, run the embeddings baseline then). At 11:45:53 AM Iris said she would update the design doc; it was updated now.

- **Design doc.** `jobs/voice-ownership/design/context_cortex_after_processor_2026-11-28.md` is v0.2: phase 1 is Qwen3-4B-Instruct-2507 only (already downloaded); the embeddings-only phase is dropped (kept in reserve as the fallback), no duplicate build. Added the dated decision record with his quoted reasoning. The after-processor runs after calls or when no call is live (measured 52.1-322.0 s per turn, too slow for live). Shadow hook: normal and enriched packages built side by side and both logged; only the normal package goes to the frontier model. No-API / local-only is a current-phase decision only. The 12-ID cap with reason codes stays a proposal pending Drayden. Prior version: `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1426-pre-qwen-phase1`. OneDrive mirror overwritten. `/workspace/opentrain` is a symlink to `/workspace/iris`, so there is no separate opentrain copy.
- **Config and live flags.** `context_cortex/cortex_config.json` untouched: `shadow_enabled_live` false, `use_for_live_packets` false. No packager, supervisor, audio or identity file was edited.
- **Backup.** `CHANGELOG.md.backup-20261128-1430-pre-cortex-qwen-phase1`. Nothing deleted.

## 2026-11-28, about 12:02 PM MST: close-out of call 8f602fd3 (relay-only)

Voice call 8f602fd3 (app 10:54:54 AM–hung-up 11:51:21 AM MST, ~56.45 min, 329 app turns). Close-out ran through `core/closeout.py` (driver-120000). SUMMARIES is relay-only; no official PC log was staged or secured. Epicenter closed copy saved at hang-up (`hot/epicenter_closed/8f602fd3_2026-11-28-115123.md`). Close-out buffer GAP.

- **Cortex baseline.** The 20-turn replay was restarted from turn 1 (`run_baseline_when_idle.py` pid 232368). As of 11:55:32 MST it had not started (0 of 20), blocked by leftover supervisor RED alerts from the hang-up stall. Mid-call drops at 11:05, 11:07, 11:10, 11:29 (~98 s), 11:33 (~89 s), and 11:42 (~3 min 10 s) were recovered by recycling connected-but-silent pulls (IRI-94 behavior in live use).
- **Design notes from the call, not standing file changes.** Cortex no-API isolation is a current-phase decision only; he called API calls the honest future path. Grok Voice was reviewed and parked (hosted xAI speech). Live link is Cloudflare quick tunnels plus a sealed ntfy address, not Tailscale. Phase one is not a clean approval (embeddings baseline vs a language-model after-processor by intuition). New building habit: offer a lighter alternative next to the thorough route.
- **Values.** Observations 24–27 from this call were queued as CG-20261128-001. Nothing was written to the values files.
- **HOT_START.** First build refused at 13,968 B (limit 13,000). Open-thread wording was tightened and standing goals were left in `where_we_are.md` under a section that is not copied into HOT_START. Rebuild succeeded at 12,734 B. Digest names relay-8f602fd3 (OK).
- **Verify.** Driver verify failed on pre-existing unclosed relays 51648e7c and 7d6e45f6 (Nov 27 evening; no SUMMARIES block). This close-out did not invent summaries for those calls. 8f602fd3 itself is recorded as PENDING for an official-log top-up.

## 2026-11-28, about 9:38 AM MST: solo-window seed repeat protection and required close-out open question (Drayden, t3005u)

The solo window had been stuck on the same seed for eight runs since Wednesday because recent close-out journal entries stopped ending with an open question. Drayden said to handle it however Iris likes.

- **Close-out procedure.** Every JOURNAL section must end with its own open question that arose from that call, not a repeat (`Open question: ...` or `**Open question for next time.** ...`). The notes template in `core/closeout.py` now includes the reminder; preflight and step 12 refuse the run if the last real line is missing. Documented in `jobs/closeout-driver/README.md`.
- **Solo window.** `jobs/thinking-box/solo_window.py` `choose_seed` skips a seed used in the last 3 consecutive runs and picks the next-newest different open question (then the existing heading fallback). The skip is logged. Recent seeds are stored in `state/solo.json` under `recent_seeds`.
- **Tests.** New cases in `tests/test_solo_window.py` and `tests/test_closeout_driver.py`. The close-out test tree now also copies `ai-memory/rolling_layers.py` and writes a `perception_window.json` with `digest_mode: near_field`, so digest can finish after the Nov 27 rolling-layers hook (a pre-existing fixture gap).
- **Backups.** `*.backup-20261128-0938` of the edited files. Nothing deleted. Audio jobs, cortex, and the watchdog were not touched. These files are not identity-core files, so `core_gate.py` was not used.


## 2026-11-27, about 11:22 PM to 11:42 PM MST: where_we_are split into IDENTITY_CORE, reference, projects, and an on-request archive (live call 36357d6c, Drayden approved at 11:22 PM)

- **where_we_are.md** is live items only (1,123 tokens) plus pointers to GUARDRAILS.md, IDENTITY_CORE Layer 2/3, and the on-request files. Design decisions and Philosophical threads sections were removed.
- **New, not loaded at call start or per turn:** `ai-memory/reference/SYSTEM_WIRING.md` (7 technical-wiring lines); 10 files under `ai-memory/projects/`; `ai-memory/archive/where_we_are_archive_2026-11-27.md` (old header, stamps, and open threads). HOT_OVERFLOW.md was left in place and is also not loaded every turn.
- **closeout.py** now rewrites the whole where_we_are file (no Design decisions tail is kept); leftover legacy sections and guardrail sentences go to overflow. Tests updated.

## 2026-11-27, about 11:20 PM to 11:40 PM MST: GUARDRAILS.md split out as a locked, load-time file (live call 36357d6c, Drayden approved)

- **New:** `ai-memory/GUARDRAILS.md` (mode 444; sha256 ebcf45cd…; Guest consent, ethics boundary, contact guards, behavior rules, standing do-nots, framing). Registered in `core/core_gate.py` (`GATED_LOAD_TIME`) and `core_files_manifest.json` (no reinit); logged in `core_change_log.md`.
- **Packager** (`jobs/voice-ownership/context_packager`): GUARDRAILS is a load-time artifact, rendered first (after identity_core) in `to_chat_window` and `to_api_messages`, never trimmed, never dropped by `total_cap_tokens`; identity_core is never dropped. `GuardrailsMissing` is raised if the file is empty. New tests `tests/test_guardrails_loadtime.py`.
- **where_we_are.md** cut to the live section with a pointer line; moved items are in `hot/HOT_OVERFLOW.md` (verbatim). `core/closeout.py` gained `scrub_wwa_head` (adds the pointer, moves guardrail sentences out of a head to overflow with a warning) and a verify invariant; template notes updated. Tests: `tests/test_wwa_guardrails.py`.
- **Load path:** `MEMORY_BOOTSTRAP.md` (GUARDRAILS right after IDENTITY_CORE; 18 Reads), `freshness_gate.py` CALL_START_FILES, `hot_tables.py` GUARDRAILS_LINE pointer in HOT_START. Backups: `*.backup-2026-11-27-2320`.

## 2026-11-24, 10:22 AM to 10:41 AM MST: Project tree cleanup, part one (voice call 946137bc)


**Backup taken first.** `/workspace/pre-reorg-backup-2026-11-24-1028.tar.gz` (984,355,478 bytes, sha256 30fd79a6…7284e22). It holds opentrain, voice-agent, companion-app, local-ai, voice-monitor, and iris-project. Its listing was verified: the file counts match the disk (10,035 entries). Pre-edit copies of every edited file are in `/workspace/tree-cleanup-2026-11-24/pre-edit-copies/`.

### Changes

1. **Root renamed.** `/workspace/opentrain` became `/workspace/iris`, as a same-disk rename at 10:31 AM MST. A compatibility link, `/workspace/opentrain -> /workspace/iris`, was created in the same command.
   - Reason: the live call's close-out watcher (pid 1301993), the hangup scripts, the routines, the memory notes, and the PC-side instructions all use `/workspace/opentrain/...`, and none of them could be changed mid-call. The watcher kept ticking after the rename (its log shows flags at 10:32, 10:35, and 10:38).
   - Reason: they are not part of the project.
4. **`apps/` folder of links** to the sibling project folders, so the tree shows the whole project: voice-agent, companion-app (IrisCall), local-ai, voice-monitor, single-instance-ai, agent-container, and grokbot-call-capture.
   - Reason: voice-monitor is running live, and companion-app holds IrisCall (priority one). Moving either of them mid-call was not safe. The links leave them where they are.
5. **Path strings updated** from `/workspace/opentrain` to `/workspace/iris`: 370 replacements in 135 files: 101 code and script files (96 .py, 5 .sh), 9 config and state JSON files, 10 files of the anti-interruption-toggle .venv (activate scripts, pip and pytest launchers, pyvenv.cfg), and 15 job READMEs. Two more were in `/workspace/voice-agent/src/voice_agent/scaffold_toggle.py`.
   - The per-file list, with before and after hashes, is in `reviews/tree-cleanup-2026-11-24/path_edits.json`.
   - `ai-memory/self_heal_tracked.json` was updated too. Reason: `self_heal_log.py` resolves real paths, so after the rename its old `/workspace/opentrain` keys would no longer match.
6. **One edit reverted:** `jobs/memory-provenance/test_provenance.py`.
   - Reason: its hash is pinned in `jobs/multi-instance/foundation/ORIGINAL_SHA256.txt`, and the path edit made the multi-instance suite fail. After the revert, that suite passes again. The file's old path still resolves through the link.

### Deliberately not changed (they still say `/workspace/opentrain` and work through the link)

- **`core_gate.py` and `ai-memory/core_files_manifest.json`.**
  - Reason: these are the core-file gate and its hash records. They should change together, and only with Drayden's agreement. `core_gate.py check` still passes (7 of 7 box hashes match).
- **Memory and identity files, HOT files, `pointers.json`, raw transcripts, `SUMMARIES.md`, close-out buffers (including the live 946137bc buffer), reports, logs, test results, backups, mirrors (iris-context/mirror, iris-portable, icloud-staging), self-heal staging snapshots, and the PC staging folders (pc, pc-new, pending-pc).**
  - Reason: these are history or records, or they must stay at parity with the PC.

### Tests (every suite, scaffold toggle at 1 and at 0, before and after the move)

The results are identical before and after the move in both toggle positions: the same counts and the same failing test names.

- Toggle 1: 1,620 run, 9 fail, 0 errors.
- Toggle 0: 1,620 run, 97 fail, 5 errors.

The move caused no failure. All the failures were there before it (decisions 4 and 5 from the code review, the scaffold toggle positions, and continuity T-4). Full details are in `reviews/Tree_Cleanup_2026-11-24.md`.

## 2026-11-24, 10:47 AM to 10:50 AM MST: Core gate moved; iris_snapshot.py retired (voice call 946137bc)

**Approval.** Drayden approved both items, spoken OK on voice call 946137bc at 10:47 AM MST.

### 1. Core-file gate moved to /workspace/iris

**Purpose.** The gate that protects the core identity files now points at the real project root, `/workspace/iris`. It no longer depends on the `/workspace/opentrain` link. Without this move, removing the link would have made `self_heal_log.py` and `jobs/self-heal/selfheal.py` stop recognising the core files as core, so self-heal could have written to them without the gate.

**Changes**
- `core_gate.py`: 2 lines changed (44 `MEMORY`, 61 deliverables copy path).
- `ai-memory/core_files_manifest.json`: 7 path strings changed.
- No hash changes. `init-manifest --force` was not used. Before and after the edit, the manifest's hashes and `generated_at` are identical.
- A note was appended to `ai-memory/core_change_log.md`.

**Backups.** `core_gate.py.backup-2026-11-24-1047-pre-gate-move` and `ai-memory/core_files_manifest.json.backup-2026-11-24-1047-pre-gate-move`.

**Verification**
- `core_gate.py check`: PASS, 7 box hashes match the manifest.
- `archive_call.py core-check`: PASS.
- Core recognition: `self_heal_log.is_core` and `selfheal.is_core` both return core for all 7 core paths under `/workspace/iris`, and non-core for `hot_tables.py`. The gate matches the new paths by plain string comparison, so it no longer needs the link.
- Tests: all 22 suites in both scaffold positions match the baseline exactly. Toggle 1: 1,620 run, 9 fail, 0 errors. Toggle 0: 1,620 run, 97 fail, 5 errors. The top-level tests pass 153 of 153, self-heal passes 21 of 21, and continuity passes 11 of 12 (the T-4 failure, already known).
- Self-heal log:
  - `core_gate.py` acknowledged as SH-20261124-001.
  - The earlier path edit to `jobs/base-agent/self_heal_log.py` acknowledged as SH-20261124-002.
  - Chain OK (11 entries).
  - Still flagged, as before today and not part of this work: `archive_call.py`, `interruption_pass.py`, `pinned_layer.py`.

### 2. iris_snapshot.py retired (kept, not deleted)

**Why it was used.** It was created on October 23, 2026 (call fd39d325) as the rolling backup for OneDrive `Iris_Context`. It rebuilt `iris-context/Iris_Master_Context.txt`, appended to `Iris_Change_Log.txt`, and staged redacted mirror copies in `iris-context/mirror/` for manual upload.

**Why it was pulled**
- It has been inactive since October 23. The two November 17 log entries were accidental `--help` runs.
- The systems inventory of November 13 marked it MERGE.

**Change.** A guard was added after the imports, plus a check at the start of `main()`. Any run, including `--help` or an import followed by `main()`, prints a retired notice and exits with code 0 without writing anything. This was verified: no file under `iris-context/` changed. The rest of the code is unchanged, so the feature can be revived by setting `RETIRED = False`.

**Backup.** `iris_snapshot.py.backup-2026-11-24-1047-pre-retire.txt`. It is named `.txt` so a `*.py` glob does not treat it as live code (code review S-4).

### 3. For Drayden's awareness (not touched)


## 2026-11-24, 11:02 AM to 11:09 AM MST: Project-root constant, paths.py (code review Stage 2, voice call 946137bc)

**Purpose.** Scripts named the project folder by its literal path, so every folder move meant editing hundreds of lines (this morning's move edited 370). This change adds one file, `paths.py`, that holds the project root, and converts the safe group of scripts to read the root from it. Drayden approved this on voice call 946137bc at 10:58 AM MST. The Git half of Stage 2 stays deferred under decision D-01, so no Git work was done.

**Terms.**
- *Project root* is the folder that holds the Iris project, today `/workspace/iris`. The old name `/workspace/opentrain` is a symlink (a pointer) to it.
- *Hard-coded root* means a script that spells out `/workspace/iris` or `/workspace/opentrain` in a string its code uses, rather than asking `paths.py`.
- *Scaffold positions* are the two settings of `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` (1 and 0). Every suite run here was done in both.

### What paths.py holds
- `PROJECT_ROOT` is the folder that contains `paths.py`, resolved through symlinks, so it reads `/workspace/iris` whether a script is reached by the new or the old name. It is computed, not typed in, so a later move needs no edit at all.
- `IRIS_PROJECT_ROOT`, when set to a non-empty path, overrides the root. This lets a test point scripts at a scratch copy. An empty value is ignored.
- `AI_MEMORY`, `TRANSCRIPTS`, `HOT` and `JOBS` are derived from the root, because many scripts share those folders.

### How a script loads it, and why
- A script in the project's top folder adds its own folder to the import path and runs `from paths import PROJECT_ROOT`. This is the pattern `archive_call.py` already uses for its neighbours.
```
import importlib.util as _ilu, pathlib as _pl
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
```
- There is no fallback to the old literal path. If `paths.py` cannot be found, the script stops with an error, because a silent fallback would bring the hard-coded root back.

### Batches (every edited file was backed up first as `<file>.backup-2026-11-24-<HHMM>-pre-paths`)
3. Six test files: `tests/test_epicenter.py`, `tests/test_hot_overflow.py`, `tests/test_perception_split.py`, `jobs/bug-003-silence/tests/test_playback_watch.py`, `jobs/self-heal/tests/test_selfheal.py`, `jobs/anti-interruption-toggle/tests/test_scaffold_toggle.py`.

In every converted file, docstrings, comments and prose text (for example the wording inside a generated PDF) were left as written, because they describe the system rather than locate files.

### Counts (live Python, same scan before and after)
- Before: 286 occurrences in 109 files (224 in code strings, 58 in docstrings, 4 in comments).
- After, not counting the two new files: 229 occurrences in 82 files (167 code, 58 docstring, 4 comment). 57 code occurrences were removed and 27 files no longer name the root at all. The new files add 6 on purpose (the `paths.py` docstring, and tests that compare against the old literal and the symlink).
- Shell scripts were not converted, by design: 7 files, 10 occurrences (2 of them still say `/workspace/opentrain`). Documentation files were not touched.

### Left for a later batch, after the call (and why)
- The call-start and hangup path, because a call is live and its hangup depends on these scripts: `archive_call.py`, `post_interaction_capture.py`, `observable_log.py`, `epicenter.py`, `hot_tables.py`, `context_map.py`, `ai-memory/build_digest.py` and `digest_lib/perception_flag.py`, `perception/`, `jobs/continuity/`, `jobs/freshness-gate/`, `jobs/closeout-buffer/`, `jobs/call-start-watcher/`, and `jobs/self-heal/selfheal.py` (27 files, 81 code occurrences).
- The live voice loop, because nothing is changed there without a discussion: `jobs/base-agent/` and the toggle copy in `jobs/anti-interruption-toggle/src/` (8 files, 11 code occurrences). `/workspace/voice-agent`, `/workspace/voice-monitor` and IrisCall were not touched.

### Tests
- Baseline (before any edit, all 22 suites): toggle 1, 1,620 run, 9 fail, 0 errors; toggle 0, 1,620 run, 97 fail, 5 errors. This matches the earlier summaries.
- After each batch, the affected suites were rerun in both positions with no new failure. After the last batch, all 22 suites were run in both positions: toggle 1, 1,629 run, 9 fail, 0 errors; toggle 0, 1,629 run, 97 fail, 5 errors. The failing tests are exactly the same ones as in the baseline. The 9 extra tests are the new `tests/test_paths.py`.
- Logs, the edit ledger (every file and its backup), and the before and after scans are in `reviews/paths-constant-2026-11-24/`.

## 2026-11-24, 11:28 AM to 11:29 AM MST: Scattered-backups archive built and verified; __pycache__ folders removed (voice call 946137bc)

**Approval.** Drayden approved two steps, spoken OK on voice call 946137bc at 11:26 AM MST, November 24, 2026: (1) build and verify the archive named in the Backup Cleanup Plan, without removing any originals; (2) delete the `__pycache__` folders listed in `delete_pycache.csv`. The special exception for `iris_snapshot.backup-2026-10-23-1354.py` was not approved and was not included.

**Purpose.** Put the 673 files proposed for ARCHIVE into one dated, verified `tar.gz`, and clear regenerable bytecode caches, so that the later decision to remove the ARCHIVE originals can be made against a checked copy.

### 1. Archive (originals left in place)

- File: `/workspace/iris/backups/iris-scattered-backups-archive-2026-11-24.tar.gz`
- Size: 16,040,088 bytes (15.3 MB). Uncompressed payload: 27,337,862 bytes (26.1 MB).
- Members: 673 files, 0 directories or other entries. Member paths are relative to `/` (for example `workspace/iris/...`, `workspace/companion-app/...`, `workspace/voice-monitor/...`). Restore with `tar -xzf <archive> -C /`.
- sha256: `b3e729361b7fd81e9ee2e1854b79b856835b8df106f7583168ab711322168ed0`
- Checksum file: `/workspace/iris/backups/iris-scattered-backups-archive-2026-11-24.tar.gz.sha256` (a copy is also in `reviews/backup-inventory-2026-11-24/`).
- Manifest: `reviews/backup-inventory-2026-11-24/archive_manifest.csv`

**Pre-check.** Each of the 673 paths in `archive.csv` still existed and still matched the inventory size and sha256. Drift: none. The unapproved `iris_snapshot.backup-2026-10-23-1354.py` was not in the list and remains in place at the project root.

**Verification.** The archive was listed (673 file members, none missing or extra), extracted into a temporary directory under `/tmp`, and every extracted member's sha256 was compared with the original file. All 673 matched. The temporary directory was then deleted. After the build, all 673 originals were still present and still matched the inventory hashes.

### 2. __pycache__ folders removed

The 136 folders listed in `delete_pycache.csv` were re-listed first. All 136 were real directories named exactly `__pycache__`. None were skipped. They were deleted as folders only. No process was killed or restarted.

- Removed: 136 folders, 1,181 files, 16,033,520 bytes (15.3 MB).
- After the deletion, none of the 136 listed paths remained.
- Report: `reviews/backup-inventory-2026-11-24/pycache_deletion_report.csv`

### Tests

The top-level suite, `python3 -B -m unittest discover -s tests -p "test_*.py"` from `/workspace/iris`, was run once in each scaffold position after the deletion (with `XAI_API_KEY` and `BASE_AGENT_BETA_LIVE_SMOKE` unset). Nothing broke.

- Toggle 1: 162 run, 0 fail, 0 errors, OK (6.572s).
- Toggle 0: 162 run, 0 fail, 0 errors, OK (6.123s).

The 162 tests are the previous 153 plus the 9 tests in `tests/test_paths.py` added earlier today. Logs are in `reviews/backup-inventory-2026-11-24/tests-after-pycache/`.

### Not done


## 2026-11-24, 11:41 AM MST: provenance.py documented as parked, not retired (code review Stage 6, voice call 946137bc)

**Purpose.** Stage 6 asks that each retired or duplicate item be decided and its reason recorded. This entry records the decision for the two copies of `provenance.py`. It is a notes-only change; no code was edited.

- **History.** `provenance.py` was built on November 18, 2026 to capture a behavior in code: tracking where each piece of data came from.
- **Drayden's assessment.** The noticing behavior it tried to capture now happens on its own, through better awareness, so it is not used in the live path.
- **Why it is kept.** It is the foundation of the multi-instance prototype and of the Android window, so it is parked, not retired.
- **Duplicates.** The two copies (`jobs/memory-provenance/` and `jobs/multi-instance/foundation/`) are identical, and one will be folded into a shared copy during later multi-instance or Android work.
- **Recorded in.** D-06 in `reviews/Code_Review_Decisions_2026-11-24.md`, and a dated note in `jobs/multi-instance/ARCHITECTURE.md`. `PROVENANCE_DESIGN.md` was deliberately left unedited, because its hash is pinned in `foundation/ORIGINAL_SHA256.txt` and an edit would fail the multi-instance tests. Backups `.backup-2026-11-24-1141`.

## 2026-11-24, 11:31 AM to 11:45 AM MST: Stage 1, "Make the tests honest" (code review Stage 1, voice call 946137bc)

**Approval.** Drayden approved Stage 1 of the Code Review Roadmap on voice call 946137bc at 11:31 AM MST, together with decisions D-04 and D-05 (reviews/Code_Review_Decisions_2026-11-24.md).

**Purpose.** A failing test suite cannot prove that a later change broke nothing. Stage 1 removes failures that came from out-of-date tests, not from faults in the code, so that the suites can be used as evidence for the stages that follow. Only test files were changed. No behavior, configuration, or source file was edited, and no process was stopped or restarted.

**Terms.**
- *Scaffold position:* the setting of the anti-interruption scaffold toggle during a test run, set with `ANTI_INTERRUPTION_SCAFFOLD_ENABLED=1` (on) or `=0` (off).
- *Allow-list:* a named exception to the forbidden-strings test.

### Backups (taken before each edit)

- `jobs/base-agent-beta/tests/test_job_budget.py.backup-2026-11-24-1132-pre-stage1`
- `jobs/base-agent-beta/tests/test_phase1.py.backup-2026-11-24-1132-pre-stage1`
- `jobs/continuity/tests/test_continuity.py.backup-2026-11-24-1138-pre-stage1`
- `CHANGELOG.md.backup-2026-11-24-1142-pre-stage1` and `reviews/Code_Review_Decisions_2026-11-24.md.backup-2026-11-24-1142-pre-stage1`

### Changes

2. **D-05, job-budget tests** (`jobs/base-agent-beta/tests/test_job_budget.py`, lines 68 to 98). The configuration check now expects the budget on, with step caps 12 and 16 (lines 77 to 79). The module's built-in defaults are still checked as built (off). `test_off_by_default_does_not_close_or_write_a_packet` became `test_on_by_default_budget_is_running` (lines 81 to 88) and `test_off_when_disabled_does_not_close_or_write_a_packet` (lines 90 onward), which keeps the original off-position checks, so the setting stays tested in both positions. Reason: Drayden's direction to match the current configuration.
3. **Continuity date dependence** (`jobs/continuity/tests/test_continuity.py`, lines 166 to 175, in `test_add_bump_render_and_caps`). *Root cause:* the test added a memory dated 2026-11-16 11:57 PM MST and then ran `memory_weight.py render`, which always measures distance from the current time and has no `--at` option. Distance is calls/3 + days/7, and the fixture holds one call after that date. Distance therefore reached 1.0 at about 2026-11-21 5:00 PM MST (calculated: 0.994 at 3:00 PM, 1.006 at 5:00 PM). From then on the memory rendered as a gist, not verbatim, and the verbatim check failed by date alone. The code behaves as designed. *Fix:* the memory's time is now set one hour before the run. Reason: the cause lay entirely in the test, and the change keeps the test's intent (a recent, high-importance memory renders verbatim).

### Tests (all 22 suites, `reviews/tree-cleanup-2026-11-24/run_suites.py`, both scaffold positions)

| Position | Before (latest baseline) | After Stage 1 |
|---|---|---|
| On (1) | 1,629 run, 9 fail, 0 errors | 1,630 run, 5 fail, 0 errors |
| Off (0) | 1,629 run, 97 fail, 5 errors | 1,630 run, 93 fail, 5 errors |

One test was added (the off-position job-budget test). Four failures were resolved in each position: the two job-budget tests, the forbidden-strings test, and the continuity test. No new failure appeared. Logs: `reviews/stage1-honest-tests-2026-11-24/` (the first pass, before the continuity fix) and `reviews/stage1-honest-tests-2026-11-24/final/`.

### Remaining failures (not fixed; outside the approved scope)

- **Off (93 fail, 5 errors), by class:**
  - *Environment:* none found.
- **Proposed fixes (not applied):**
  1. Mark the scaffold-feature tests as on-position tests, by pinning `ANTI_INTERRUPTION_SCAFFOLD_ENABLED=1` in those test classes, and add short off-position tests that check the plain behavior instead.
  3. Run the conduct evaluations with the scaffold pinned on, since they score the scaffold, and add an off-position profile.

### Related finding (recorded, not acted on)


### Not changed


## 2026-11-24, 11:47 AM MST: Standing behavior decision D-08, plain failure message always on (voice call 946137bc)

**Purpose.** This entry records a behavior decision so that future changes respect it. No code was changed.

- **Decision (Drayden).** When the model fails, the agent always returns the plain "something went wrong" message instead of an empty reply, even with the anti-interruption scaffold off. It applies across all suites and agents.
- **Status.** Recorded in D-08 of `reviews/Code_Review_Decisions_2026-11-24.md`. The `conduct.py` source fix and the test confirmation in both positions are pending as a separate approved batch. Backups `.backup-2026-11-24-1147`.

## 2026-11-24, 11:48 AM MST: D-09, budget-cap status mismatch archived as historical (voice call 946137bc)

**Purpose.** This entry keeps a complete record of a known inconsistency so it is not rediscovered as a new fault. No code was changed.

- **Status.** Archived as historical, non-urgent legacy, in D-09 of `reviews/Code_Review_Decisions_2026-11-24.md`. Both copies are left as they are. Backups `.backup-2026-11-24-1148b`.

## 2026-11-24, 11:49 AM to 11:52 AM MST: D-10, streaming-asr-research filed and removed (code review Stage 6, voice call 946137bc)

**Purpose.** The November 18 streaming ASR research write-up is kept as a historical note in the research layer, and the leftover folder is removed, so the upcoming audio tone and quality work starts from a clean slate for this item.

**What the research was.** The report, written about 9:50 PM MST on November 18, 2026, during voice call c772f89e, compared streaming speech-to-text options meant to replace the PC capture's faster-whisper `base.en` CPU worker, which lagged the spoken log by about twenty seconds because recognition waited on queued clips. It recommended trying xAI `grok-voice-transcribe-2.0` first, with Deepgram Nova-3 as the best cloud alternative and sherpa-onnx streaming Zipformer as the best local fallback. The work was research only; nothing was installed or wired into the live path.

**Reason (Drayden).** The idea went nowhere because processing audio on Iris's machine (the box) trumps the streaming-ASR approach.


**Archive and restore.** The folder is fully inside `/workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz` (sha256 a581dca9b847d8c088a3b98b63e33eafb3218a969fc0a59359340dad67169e61). Both files were re-hashed against the archive members and matched. Restore: `tar --absolute-names -xzf /workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz /workspace/streaming-asr-research`.

**Folder removed.** `/workspace/streaming-asr-research` was removed at 11:52:46 AM MST, America/Phoenix. No test suite referenced the folder. The other five Stage 6 leftovers were left in place. Backups of the decision file and this changelog: `.backup-2026-11-24-1152`. The document-layer manifest backup is `reviews/OneDrive_Document_Layer_2026-11-24.md.backup-2026-11-24-1151`.

## 2026-11-24, 11:48 AM to 11:53 AM MST: Archived backup originals removed (voice call 946137bc)

**Approval.** Drayden gave the second OK on voice call 946137bc at 11:45 AM MST, November 24, 2026, to remove the 673 original files that had already been packed and verified in `/workspace/iris/backups/iris-scattered-backups-archive-2026-11-24.tar.gz`.

**Pre-check.** The archive's sha256 was recomputed and matched `b3e729361b7fd81e9ee2e1854b79b856835b8df106f7583168ab711322168ed0` as recorded at the earlier verification. Each of the 673 originals was then compared with the hash of the corresponding archived member. `lsof` is not installed on this machine; open files were checked through `/proc/*/fd` and `fuser`. No original was missing, changed, or held open by a running process.

**Removal.** 673 files were deleted, 0 were skipped, and 27,337,862 bytes (26.1 MB) were freed. Only regular files on the 673-member list whose current hash matched the archived member were removed. The archive itself was left in place and still has the same sha256. No directories were removed: the plan did not list backup-only folders as directory units to remove. New November 24 safety copies (`*-pre-stage1`, `*-1141`, and `*-pre-paths`) were not in the list and remain on disk. `iris_snapshot.backup-2026-10-23-1354.py` was not in the list and remains at the project root. Voice-monitor (pid 2026) and the live close-out watcher (pid 1301993) were not signalled and kept running.

**Restore spot-check.** Five members, chosen with seed 20261124, were extracted into `/tmp/restore-check`. All five restored hashes matched the archive. The originals of those five were already gone, as expected. The scratch directory was then removed.

**Tests.** The top-level suite and all 22 suites (`reviews/tree-cleanup-2026-11-24/run_suites.py`) were run in both scaffold positions through the `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` environment override. The live configuration was not edited. The results match Stage 1 exactly.

- Top-level tests, toggle 1: 162 run, OK.
- Top-level tests, toggle 0: 162 run, OK.
- All 22 suites, toggle 1 (on): 1,630 run, 5 fail, 0 errors, 2 skipped. Same totals and the same failing tests as Stage 1.
- All 22 suites, toggle 0 (off): 1,630 run, 93 fail, 5 errors, 2 skipped. Same totals and the same failing tests as Stage 1.

**Ledger.** `reviews/backup-inventory-2026-11-24/originals_removed_2026-11-24.csv` records every path, size, sha256, and the deleted-or-skipped reason. Test logs are in `reviews/backup-inventory-2026-11-24/tests-after-originals-removed/`.

## 2026-11-24, 11:51 AM to 11:56 AM MST: D-11, call_context.py copies consolidated (code review Stage 6, option A, voice call 946137bc)

**Approval.** Drayden approved option A at 11:51 AM MST, November 24, 2026, on voice call 946137bc, and gave discretion to keep whatever captures fully and is most efficient for Iris's operation. The audit is `reviews/Call_Context_Copies_Audit_2026-11-24.md`.

**History (recorded at Drayden's direction).** The script began as a two-hour wall-clock window, then became a size cap (about 100 KB of the most recent spoken text), then gained a lean start view on November 13, 2026. The near-field digest was approved on November 14 as the call-start stand-in, and on November 18 that digest was moved to Iris's computer (the box).

**Kept.** `ai-memory/digest_lib/call_context.py` is the single canonical copy on the box (18,882 bytes, sha256 42f090f236b288f28e38bc747b8e8cb31b8caedf508dd83f095e836523172ef8). Its code was not changed. `build_digest.py` still imports it.

**Changed.** Import paths only, after backups:
- `tests/test_perception_split.py` now loads `ai-memory/digest_lib` instead of `pc-new`. Backup: `tests/test_perception_split.py.backup-2026-11-24-1152-pre-call-context-retarget`.
- `jobs/context-regression/test-2026-11-18/build/simulate_start.py` was retargeted the same way. Backup: `jobs/context-regression/test-2026-11-18/build/simulate_start.py.backup-2026-11-24-1152-pre-call-context-retarget`.

**Archived, then removed.** `/workspace/iris/backups/call-context-copies-archive-2026-11-24.tar.gz` (6,374 bytes, sha256 fd8051f13f2466ef5c6a78f544535af847d20986a1c180a5b4a2c8284f671b93; checksum file beside it). Members: `pc-new/call_context.py` and `jobs/canonical-move/pc-src/call_context.py`, each verified by hash against the original (same sha256 as digest_lib) before the originals were removed. The two folders were kept, because they still hold other referenced files. Restore: `tar -xzf /workspace/iris/backups/call-context-copies-archive-2026-11-24.tar.gz -C /workspace/iris`.

**References.** No live code or runner still points at the removed files. The historical path-edit ledger `reviews/paths-constant-2026-11-24/batch3.py` still mentions the old `pc-new` import and was left unchanged.

**Fourth fork, read-only.** `/workspace/grokbot-call-capture/call_context.py` was not changed and was not copied to or from the PC. Diff against digest_lib: the only difference is the November 13 start-view feature (no `start` command, no `hot_window_start.txt`; `write_hot_window` writes only the 100 KB window). Parser, size cap, search, and lookup match. That fork is the box snapshot of the PC capture tool that rebuilds the 100 KB hot window at call start and handles older-speech search.

**Tests.** `tests.test_perception_split`: 13 run, OK. Full suites in both scaffold positions (`reviews/tree-cleanup-2026-11-24/run_suites.py`, `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` override only; live configuration not edited). Logs: `reviews/call-context-retarget-2026-11-24/`.
- Toggle 0 (off), 11:55:05 to 11:56:00 AM MST: 1,609 run, 93 fail, 5 errors, 2 skipped. The 21-test drop is a separate cause: another executor removed `/workspace/iris/jobs/bug-003-silence` after the on-position run (present at 11:55:05 AM MST, gone at 11:56:00 AM MST; runner: `NOT RUN: [Errno 2] No such file or directory`). Fail and error counts otherwise match the baseline (93 fail, 5 errors). This work added no new failures. Top-level tests (162) passed in both positions.

**Recorded in.** D-11 in `reviews/Code_Review_Decisions_2026-11-24.md`. Backups of the decision file and this changelog: `.backup-2026-11-24-1157-pre-d11`. IrisCall, the live voice loop, and the grokbot-call-capture fork were not touched.

## 2026-11-24, 11:50 AM to 11:58 AM MST: D-12, bug-003-silence filed and removed (code review Stage 6, voice call 946137bc)

**Purpose.** The BUG-003 playback-confirmation and silence-watchdog notes are kept as historical research documents, and both leftover folders are removed, so this Stage 6 item no longer sits in the live tree or in the official test runner.

**What it was.** The job was staged on November 18, 2026, after call ab077de1, when a queued vault search result never became speech and a long Bot silence ran through his check-ins. It could flag that case and write a recommendation only. It was never wired into the live voice loop and was never started on the PC. The pending-PC copy was not pushed.

**Reason (Drayden).** We've evolved past the silence-capture strategies from that era and have different approaches now.


**Archive and restore.** Both folders are inside `/workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz` (sha256 a581dca9b847d8c088a3b98b63e33eafb3218a969fc0a59359340dad67169e61). All 13 regular source, note, test, and test-result files were re-hashed against the archive members and matched. Restore: `tar --absolute-names -xzf /workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz /workspace/iris/jobs/bug-003-silence /workspace/iris/pending-pc/bug-003-silence`.

**Runners.** Official runner going forward: `reviews/tree-cleanup-2026-11-24/run_suites.py` (the Stage 1 runner). The suite line was removed after backup `run_suites.py.backup-2026-11-24-1155-pre-d11`. Historical runners `/workspace/tree-cleanup-2026-11-24/run_suites.py` and `reviews/paths-constant-2026-11-24/run_suites_subset.py` were left in place with the suite line commented and a dated note. Logs were not rewritten.

**Folders removed.** `/workspace/iris/jobs/bug-003-silence` and `/workspace/iris/pending-pc/bug-003-silence` were removed at 11:55:18 AM MST, America/Phoenix.

**Tests.** Official suites, both scaffold positions, environment override only. Logs: `reviews/stage6-bug003-removed-2026-11-24/`.
- On: 1,609 run, 5 fail, 0 errors, 2 skipped (Stage 1 was 1,630 run, 5 fail).
- Off: 1,609 run, 93 fail, 5 errors, 2 skipped (Stage 1 was 1,630 run, 93 fail, 5 errors).
The 21-test drop is the removed bug-003 suite, which had passed in Stage 1. Failure counts are unchanged. Backups of the decision file and this changelog: `.backup-2026-11-24-1158`. The document-layer manifest backup is `reviews/OneDrive_Document_Layer_2026-11-24.md.backup-2026-11-24-1154`.

## 2026-11-24, 12:04 PM to 12:09 PM MST: D-13, asr-box, audio-pipe, and opus-capture filed and removed (code review Stage 6, chat)

**Purpose.** Three Stage 6 audio-pipeline leftovers that were not on the live path are kept as historical research notes and removed from the tree, so the upcoming audio tone and quality work starts from a clean slate for these items. `/workspace/silence-threshold` was left in place, because the scaffold toggle tests still depend on it.

**What they were.** `asr-box` (November 18, 2026) was a box-only sherpa-onnx streaming recognizer, step one of a planned audio pipe. `audio-pipe` (November 18, 2026, voice call c772f89e) was the later PC-to-box live speech-to-text pipe; it last ran on November 20 and was not used for this call. `opus-capture` (November 15, 2026, voice call 76887a7d) was Phase 1 raw Opus capture, built and tested offline and never made active.

**Reason (Drayden).** On the 12:04 PM MST chat he said "Yes, on the whole thing," approving these remaining leftovers except silence-threshold. The earlier Stage 6 direction on voice call 946137bc was to keep only what is currently in use for the live audio path, because the audio tone and quality build starts from a clean slate.


**Archive and restore.** All three folders are inside `/workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz` (sha256 a581dca9b847d8c088a3b98b63e33eafb3218a969fc0a59359340dad67169e61). All 2,786 regular files and four venv symlinks were re-hashed against the archive members and matched. Restore: `tar --absolute-names -xzf /workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz /workspace/asr-box /workspace/audio-pipe /workspace/opus-capture`.

**Folders removed.** `/workspace/asr-box`, `/workspace/audio-pipe`, and `/workspace/opus-capture` were removed at 12:07:25 PM MST, America/Phoenix. `/workspace/silence-threshold` was not removed. call-start-watcher was not edited.

**Tests.** Official suites, both scaffold positions, environment override only. Logs: `reviews/stage6-audio-leftovers-removed-2026-11-24/`.
- On: 1,609 run, 5 fail, 0 errors, 2 skipped.
- Off: 1,609 run, 93 fail, 5 errors, 2 skipped.
These totals match the post-D-12 baseline exactly. The anti-interruption-toggle suite still passed. No new failure appeared. Backups of the decision file and this changelog: `.backup-2026-11-24-1209`. The document-layer manifest backup is `reviews/OneDrive_Document_Layer_2026-11-24.md.backup-2026-11-24-1206`.

## 2026-11-24, 1:02 PM to 1:05 PM MST: Usage study filed as historical research (voice call 870460f1)

**Purpose.** The November 17 usage study is kept as historical study material for the future usage system design. It is not part of the code review.

**Reason (Drayden).** On this call, at about 1:02 PM MST, he said the scheduled-pull decision is dropped: this has nothing to do with the code review and will be used later as reference when designing the whole usage system.

**What was filed.** The November 17, 2026 study, built from Cursor / Grok CSV exports covering 1–17 November 2026. Its headline finding is that inferred strict conversation accounted for 2.0% of event tokens in that window. Today's usage-CSV automation research note is filed beside it as a companion reference, not as an approved pull or routine.


**Email check.** All three files were scanned before upload; none contained an email address. Raw usage CSVs were not copied into the bucket and were not uploaded; they remain on this computer only.

**No OneDrive deletes or moves.** A backup of the document-layer manifest was taken first: `reviews/OneDrive_Document_Layer_2026-11-24.md.backup-2026-11-24-1305`. Changelog backup: `CHANGELOG.md.backup-2026-11-24-1305`.

## 2026-11-24, 1:02 PM to 1:08 PM MST: D-08, plain failure message always on (voice call 870460f1)

**Approval.** Drayden approved the fix on voice call 870460f1 at 1:01 PM MST, on Iris's recommendation (decision D-08 in reviews/Code_Review_Decisions_2026-11-24.md).

**Purpose.** When the model fails, the agent must give the plain "something went wrong" statement instead of an empty reply, whether the anti-interruption scaffold is on or off. Before this change, the statement came only through the scaffold's stall rule, so turning the scaffold off left the user with silence after a model failure or a hard budget cap.

**Terms.**
- *Plain failure statement:* the one-sentence-per-part message "State: … Cause: … Corrective actions: … Stand-by: …", in which the cause is stated only with evidence and is otherwise "unknown."
- *Stall rule extras:* the scaffold features that stay off with the scaffold: one statement per stall with repeat suppression, and the check for looping reassurance.

### Backups (taken first)

- `jobs/base-agent-beta/backups/d08-2026-11-24-1302/conduct.py`
- Both match the pre-edit file (sha256 d6b830a0…). They were placed in the backups folders, not beside the source, so that no extra file sits inside either package.
- `CHANGELOG.md.backup-2026-11-24-1306-pre-d08` and `reviews/Code_Review_Decisions_2026-11-24.md.backup-2026-11-24-1306-pre-d08`

### Change (the same in both files; 18 lines added, none removed)

- `conduct.py`, after line 290: a constant `PLAIN_FAILURE_STALLS = ("model-", "job-budget-")`, which names the stall ids used by the two failure paths in `loop.py` (`_model_failed` and the hard budget cap).
- `conduct.py`, `Conduct.stall`, scaffold-off branch (new lines 569 to 582): for those stall ids only, the plain failure statement is composed in the same format as before and logged under the existing `stall_statement` action, with `scaffold="off"`. The no-interrupt core still applies: if the user is mid-turn, the statement is held as an active fault and not spoken. Every other stall still logs `stall_rule_disabled` and returns nothing when the scaffold is off.
- Reason for this shape: it is the smallest change that keeps the plain statement in the always-on core without touching `loop.py`, the scaffold toggle, or the scaffold-on path. With the scaffold on, behavior is unchanged.

### Tests


|---|---|---|
| On (1) | 17 of 17 pass | 17 of 17 pass |
| Off (0) | 17 of 17 pass | 17 of 17 pass |

A first version logged a new action name, and two tests that count `stall_statement` events still failed with the scaffold off. The log line was changed to use the existing `stall_statement` action, and all 34 then passed.

**Official suites** (`reviews/tree-cleanup-2026-11-24/run_suites.py`, all 22 suites; logs in `reviews/d08-plain-failure-2026-11-24/`):

| Position | Baseline (after D-13) | After D-08 |
|---|---|---|
| On (1) | 1,609 run, 5 fail, 0 errors | 1,609 run, 5 fail, 0 errors |
| Off (0) | 1,609 run, 93 fail, 5 errors | 1,609 run, 58 fail, 5 errors |


### Records not updated (for Drayden's attention)


## 2026-11-24, 1:01 PM to 1:07 PM MST: Feature snapshot folders archived; stray iris_snapshot backup moved; copy-based retention rule written down (voice call 870460f1)

**Approvals.** Drayden approved three related steps on voice call 870460f1:

- At 12:57 PM MST: after the who-initiated trace of the ten feature snapshot folders, archive them out of `/workspace/iris/backups/`. His words: they don't need to be live, built and unzipped where they are; put them somewhere archived; keep them intact and retrievable.
- At 12:59 PM MST, Decision 7: move `/workspace/iris/iris_snapshot.backup-2026-10-23-1354.py` out of the project root into `/workspace/iris/archive/` in a non-importable form. His words: not live code, just an old duplicate.
- At 1:01 PM MST, Decision 1: write the retention rule from the backup-cleanup plan's section 6 into `ai-memory/RETENTION_POLICY.md` as a new appended section on copy-based backups. Write it down only; do not apply the rule (no pruning). Do not change the October 21 transcript rules.

**Who initiated the ten folders.** None of the ten was created because he asked to freeze or snapshot that folder. He asked for the underlying feature work; Iris made each folder under the standing "back up before every edit" practice, or as a close-out or filing copy. The table, dates, quotes, and restore commands are in `/workspace/iris/archive/README.md`.

**Feature snapshot archive.** `/workspace/iris/archive/feature-snapshots-2026-11-24.tar.gz` is 565,863 bytes, with 122 file members and sha256 `30b2688e0e67c02e24ec33eee2b5b9641e713f0f61d730751c66cd328ca03a77`. Member paths are the folder names as they stood under `backups/`. Every member's hash matched the original before the ten folders were removed. `lsof` is not installed; open files were checked through `/proc/*/fd`. None of the listed files was open or changed. All ten original folders were then removed from `backups/`. Nothing else in `backups/` was removed.

**Restore spot-check.** Three members, chosen with seed 20261124, were extracted into `/tmp/feature-snapshot-restore-check`. All three restored hashes matched the archive, and the originals of those three were already gone. The scratch directory was then removed.

Restore: `tar -xzf /workspace/iris/archive/feature-snapshots-2026-11-24.tar.gz -C /workspace/iris/backups`

**Decision 7.** A search found no Python `import` or `from` of `iris_snapshot.backup-2026-10-23-1354`. The file (11,998 bytes, sha256 `f5cd929d0f7af2d3005742721c73c48d9aa0110641d76bd0b4354ef195626bf0`) was packed as the non-importable member `iris_snapshot.backup-2026-10-23-1354.py.txt` in `/workspace/iris/archive/iris_snapshot.backup-2026-10-23-1354.tar.gz` (5,303 bytes, sha256 `60a90adaf901be9ce8502bef167fc8e29e1e4afc0b15d7b03f4bf51b14943096`). The packed member's hash matched, and the root copy was then removed. The live `iris_snapshot.py` and the other two backups, `iris_snapshot.py.backup-2026-10-23-1215` and `iris_snapshot.py.backup-2026-11-24-1047-pre-retire.txt`, were not touched. A restore of the packed member also matched.

**Decision 1 (written down only).** `RETENTION_POLICY.md` is not listed in `jobs/multi-instance/foundation/ORIGINAL_SHA256.txt` (that pin file lists only the four provenance files) and is not among the six core identity files in `ai-memory/core_files_manifest.json` or governed by `core_gate.py`. The file was backed up first (`ai-memory/RETENTION_POLICY.md.backup-2026-11-24-1303-pre-copy-rule`), re-read, and a new section, "Copy-based Backup Retention Policy," was appended, dated 2026-11-24, approved by Drayden 1:01 PM MST, call 870460f1. A diff against the backup shows only the appended lines; the October 21 transcript rules are unchanged. The rule keeps the newest three copies of each file, plus the first copy from each of the last seven days, plus the weekly zips named in the plan; November 24 safety copies and core-file backups stay as standing keeps; raw transcripts and `SUMMARIES.md` are never touched. The newest-three / seven-day thinning was not applied. No backup was pruned under this write.

**Tests.** Official suites (`reviews/tree-cleanup-2026-11-24/run_suites.py`) were run in both scaffold positions through the `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` environment override. The live configuration was not edited. Logs: `reviews/backup-inventory-2026-11-24/tests-after-feature-archive/`.

- Toggle 0 (off): 1,609 run, 58 fail, 5 errors, 2 skipped. Same totals as the post-D-08 baseline recorded earlier this hour. Compared with Stage 1 (1,630 run, 93 fail, 5 errors), the 21-test drop in the run count is the approved D-12 removal of `bug-003-silence`, and the 35 cleared off-position failures are the D-08 plain-failure-statement change, not this archive work. No new failure appeared. Top-level tests: 162 run, OK, in both positions.

Voice-monitor (pid 2026) was not signalled and kept running. The earlier close-out watcher (pid 1301993, for call 946137bc) was no longer listed by the time this work ran; nothing was signalled to stop or restart it.

**Records.** Archive README and checksums: `/workspace/iris/archive/`. Changelog backup: `CHANGELOG.md.backup-2026-11-24-1307-pre-feature-archive-retention`. Plan status: section 12 of `reviews/Backup_Cleanup_Plan_2026-11-24.md`.


**Approval.** Drayden approved the update on voice call 870460f1 at 1:07 PM MST.



**Change.** In `verify/manifest.json`, line 21, the `base/base_agent_beta/conduct.py` entry changed from `d6b830a0…dbda6b9a5` to `574cfbe0f0ace601a20f7597e689d11595275251a03ecdc90ba82d78c4a143c8`. The hash was recomputed from the file with `sha256sum` (33,708 bytes); it was not copied from an earlier note. The manifest stores hashes only, not sizes. Nothing else in the file changed, and it still parses as JSON. `sweep/config.json` was not touched, because updating it is not approved.

**Verification.** `verify_install.py --no-fix --out /tmp/cr/verify` was run with `XAI_API_KEY` unset. `--no-fix` keeps step 0 from rewriting any file, and the reports went to `/tmp`. The script confirmed that the package was untouched by the run. `conduct.py` no longer appears among the changed files. Remaining findings, reported and not fixed:
- FAIL (integrity): `STATUS.md` and `sweep/config.json` differ from the November 18 build manifest.
- WARN: `X_CORRIDOR_DESIGN_HELD_2026-11-19.md` is not in the manifest.
- WARN: a `backups/` folder is present in the package.
- WARN (suites): the same 5 known conduct-eval failures (open decision TT-05).
- The other checks passed: forbidden-name repair, clean start, scripted conversation, restart and persistence.

- On: overlay 198/198, copy of base 328/328, conduct-eval 26/31 (5 known).
- Off: overlay 198/198, copy of base 15 failures and 2 errors (scaffold-feature tests), conduct-eval 22/31 (9 known).
These match the post-D-08 results.


**Approval.** Drayden approved "fixing whatever's needed for a clean slate" on voice call 870460f1 at 1:09 PM MST.


**Backups.**
- The CHANGELOG backup is `CHANGELOG.md.backup-2026-11-24-1312-pre-clean-slate`.

**Findings and fixes.**
1. **`STATUS.md` (re-pinned, content kept).**
   - The November 18 copy pinned by the manifest is `backups/bookkeeping-2026-11-18-1426/STATUS.md`; its hash matches the pin exactly.
   - The current file adds only the legitimate "November 18, 2:10–2:26 PM MST" section, written five minutes after the manifest was built. Today a dated section recording this work was appended.
   - Manifest entry: `8059394c…` changed to `7eab1a80f152fc703bd9402100c2190d076064fd796155b7ac176e9975102117`.
2. **`sweep/config.json` (re-pinned, content kept).**
   - The pinned November 18 copy is `backups/bookkeeping-2026-11-18-1426/config.json`; its hash also matches.
   - The later change is the approved bookkeeping from November 18 at 2:26 PM MST: new hashes for the three forbidden-name test edits that Drayden approved at 2:20 PM MST. That content is current, so the file was not reverted or edited.
   - Manifest entry: `80dc7be5…` changed to `37a60fb70f5f8c6ea3f8962b58996457514474349fbdada245c43b9a707b7291`.
   - Not changed: its approved hash for `conduct.py` (`797d6b3a…`) predates the November 18 toggle job and D-08. The release sweep, which is a separate check from the install check, will keep flagging it until that entry is approved for an update.
3. **`backups/` warning (moved out of the package).**
   - The verify script has no exclusion setting; it warns whenever the folder exists. Moving the folder was therefore the less disruptive option, compared with editing the verify script.
   - No script or configuration file reads that path. The only code reference is an exclusion in `tests/test_forbidden_name.py`, which is harmless when the folder is absent.
4. **Verify history note (corrected).**
   - `verify/baseline.json` said the live base still fails the two job-budget tests. It now says the live base received the same correction on November 24 (D-05) and passes them.
   - Confirmed: `tests.test_job_budget` in `jobs/base-agent-beta` returns OK.
   - `verify/` files are not covered by the manifest, so no re-pin was needed.
5. **`X_CORRIDOR_DESIGN_HELD_2026-11-19.md` (left in place, not added to the manifest).**
   - It was not moved, because hot memory points to its current path.
   - The verify script reports it as a warning only. Moving it out of the package is raised for Drayden's decision.
6. **TT-05 conduct-evaluation failures (5): left alone**, pending Drayden's decision.

**Verification.**
- `verify_install.py --no-fix --out /tmp/cr/verify2`, run with `XAI_API_KEY` unset, exits 0 with **OVERALL: PASS with warnings**.
- Steps 0, 1, 3 and 4 pass.
- Step 2 warns: the 5 known TT-05 failures.
- Step 5 warns: the X_CORRIDOR file is unlisted. The package matches the manifest otherwise, and the backups warning is gone. The script confirmed the package was untouched by the run.

- On: overlay 198/198, copy of base 328/328, conduct-eval 26/31 (5 known).
- Off: overlay 198/198, copy of base 15 failures and 2 errors (scaffold-feature tests), conduct-eval 22/31 (9 known).
These are unchanged from the earlier runs today.


## 2026-11-24, 1:23 PM to 1:26 PM MST: D-11 addendum, dormant call_context.py copies restored and marked (voice call 870460f1)

**Approval.** At 1:23 PM MST, November 24, 2026, on voice call 870460f1, Drayden revised D-11: do not lose detail, keep live things working, and park the rest for later analysis.

**Live copy, untouched.** `ai-memory/digest_lib/call_context.py` was not edited. sha256 confirmed 42f090f236b288f28e38bc747b8e8cb31b8caedf508dd83f095e836523172ef8. The two tests retargeted under D-11 still import digest_lib.

**Restore.** `pc-new/call_context.py` and `jobs/canonical-move/pc-src/call_context.py` were restored from `backups/call-context-copies-archive-2026-11-24.tar.gz` (archive sha256 fd8051f13f2466ef5c6a78f544535af847d20986a1c180a5b4a2c8284f671b93, kept). Each restored file matched its archived member: sha256 42f090f236b288f28e38bc747b8e8cb31b8caedf508dd83f095e836523172ef8 (18,882 bytes).

**Sidecar notes.** `call_context.DORMANT.md` was written beside each dormant copy, including the fourth fork, so the `.py` files stayed byte-identical.
- `pc-new/`: staging copy that two tests used until November 24; dormant.
- `jobs/canonical-move/pc-src/`: snapshot from the November 18 digest move; nothing used it.
- `/workspace/grokbot-call-capture/`: box snapshot of the PC capture tool from November 17; a different job (100 KB window and search, no start view); kept for comparison with the live PC copy. sha256 unchanged: cd03959926724edbb687d40423ce9b7fcc0cbf3a0b9142a90136a873be208ecf.

**Tests.** Official suites, environment override only. Logs: `reviews/call-context-d11-addendum-2026-11-24/`.
- On, 1:24:51 PM to 1:25:50 PM MST: 1,609 run, 5 fail, 0 errors, 2 skipped.
- Off, 1:25:50 PM to 1:26:45 PM MST: 1,609 run, 58 fail, 5 errors, 2 skipped.
These match the latest baseline. No new failure appeared.

**Recorded in.** D-11 addendum in `reviews/Code_Review_Decisions_2026-11-24.md`. Backups: `.backup-2026-11-24-1327-pre-d11-addendum`. No deletions. The archive was kept. Drayden's PC was not accessed. IrisCall and the live voice loop were not touched.




**Backups.**

**1. Held X-corridor design moved.**
- Pointers updated to the new path:
  - `ai-memory/hot/HOT_OVERFLOW.md`: three lines.
- No pointer exists in `HOT_START.txt`, `where_we_are.md`, the digest, or `pointers.json`.
- None of the edited files is a core file. `core_gate.py check` passes: 7 box hashes match.
- Left as written, by instruction or because they are records:
  - `ai-memory/transcripts/summaries/SUMMARIES.md` (four mentions).
  - Raw transcripts, the chat export, and the epicenter experiment snapshots.
  - `reviews/backup-inventory-2026-11-24/tarball_members_redacted.txt`, a historical list.
  - All `.backup-*` and `backups/` copies, and earlier CHANGELOG entries.

**2. Sweep fingerprint.**
- The sweep's other Nov 18 finding (`scaffold_toggle.py` is not on its approved list) was not in this approval and remains. The sweep was not run, because it writes reports inside the package.

**3. TT-05 archived as decision D-14** in `reviews/Code_Review_Decisions_2026-11-24.md` (appended).
- Verify's `baseline.json` already listed the five; its reason text now cites D-14. The script has no way to hide a known set, so it still prints one known-failures warning.
- The sweep has no allow list.

**Install manifest re-pinned.**
- `STATUS.md`: `7eab1a80…` changed to `e5c69bd0692e69f48a4cc8e43d3117640b0eb8632e24ac77204cd4b0fcd8ff67`.
- `sweep/config.json`: `37a60fb7…` changed to `cab85f1ba6f65282390b500e9321cae40cbbc65eb65ce6ae2de216dc4f041c75`.
- The corridor doc was never in the manifest, so the manifest count stays 136.


**Verification.**
- `verify_install.py --no-fix`, run with `XAI_API_KEY` unset (reports in `/tmp/cr/verify4`), exits 0: **OVERALL PASS with warnings**.
- Steps 0, 1, 3, 4 and 5 pass. Step 5 is now a clean PASS: the package matches the manifest, no unlisted files, no backups folder, and no forbidden name.
- Step 2 warns only for the five D-14 archived failures. The script confirmed the package was untouched by the run.

- On: overlay 198/198, copied base 328/328, conduct-eval 26/31.
- Off: overlay 198/198, copied base 15 failures and 2 errors (scaffold-feature tests), conduct-eval 22/31.
These are unchanged from earlier today.





**Changes.**
- **`verify/manifest.json` re-pinned:**
  - `sweep/config.json`: `cab85f1b…` changed to `9aa37984f1389c40512e44922c27f52ef79fa6b671a835671e1aac92af1c4897`.
  - `STATUS.md`: `e5c69bd0…` changed to `1e1dbca8524cd79140f76183afa52c181ca36678b87331b6a208fd65321f64c4`.
- **Decisions file:** "D-14 addendum" appended to `reviews/Code_Review_Decisions_2026-11-24.md`.
- `scaffold_toggle.py` itself, the live scaffold configuration, the PC, IrisCall and running processes were not touched.

**Verification.**
- **Install check** (`verify_install.py --no-fix`, `XAI_API_KEY` unset, reports in `/tmp/cr/verify5`): exit 0, OVERALL PASS with warnings. Steps 0, 1, 3, 4 and 5 pass. The forbidden-name scan (case-insensitive) finds nothing. The only warning is step 2, the five D-14 known failures.
- **Release sweep:** run against temporary copies of the package (`/tmp/cr/sweep_before` and `/tmp/cr/sweep_after`), so the package's own `sweep/reports/` is unchanged; its latest report is still November 18.
  - Before: 6 of 8, with copy integrity failing only on `scaffold_toggle.py`.
  - After: 7 of 8, and copy integrity passes (14 approved exceptions, 3 approved additions).
  - The remaining fail is the evaluation's own tests at 26/31, the D-14 archived failures. The sweep has no allow list for them.

## 2026-11-24, 2:03 PM to 2:20 PM MST: paths.py post-call batch, partly done and paused because a call started

**Purpose.** This continues the project-root constant from the 11:02 AM entry. It converts the scripts that were held back during the morning call, so that they read the project root from `paths.py` instead of naming `/workspace/iris`. Drayden approved it in chat at 2:03 PM MST, on the understanding that no call was live.

**Method.** The method is the same as in batches 1 to 4. Each file was backed up first as `<file>.backup-2026-11-24-<HHMM>-pre-paths`. Only plain path strings that start with the root were changed, and each new expression gives exactly the same string as before. Docstrings, comments and printed help text were left as written. After each batch, the official runner was run in both scaffold positions (set by environment variable only) and compared with a fresh baseline. That baseline was taken at 2:03 PM: toggle 1 gave 1,609 run and 5 failures; toggle 0 gave 1,609 run, 58 failures and 5 errors.

**Batch P1 (done, 2:06 PM).** `epicenter.py`, `context_map.py`, `hot_tables.py`, `perception/perception.py`, `ai-memory/build_digest.py` (8 literals). Both positions matched the baseline exactly.

**Batch P2 (done, 2:11 PM).** `archive_call.py`, `jobs/continuity/continuity_common.py`, `jobs/continuity/hot_section.py`, and `jobs/freshness-gate/` `eval_existing_digest_check.py`, `freshness_gate.py`, `relay_closeout.py`, `unclosed_calls.py` and `tests/test_unclosed_calls.py` (13 literals). Both positions matched the baseline exactly.

**Batch P3 (rolled back, 2:17 PM).** This batch covered the closeout-buffer and call-start-watcher scripts. At 2:16:16 PM a closeout-buffer watcher started for call 08ff8c7d, which means a call had begun, so the batch's test run was stopped and its 7 files were restored from their backups. Each restored file was confirmed byte-identical to its backup. Those backups already contained another session's 2:14 PM edits to `icb_lib.py`, `call_start_watcher.py` and its test, so that work is kept. The rule behind this rollback is that scripts a live call's hangup depends on are not changed during the call. The running watcher was not touched.

**Not started.** Batch P4 has not been started: `jobs/self-heal/selfheal.py` and, in `jobs/base-agent/`, `interruption_pass.py`, `pinned_layer.py` and `self_heal_log.py`. Nine portable modules are held back on purpose: `post_interaction_capture.py`, `observable_log.py`, both `perception_flag.py` files, the three `scaffold_toggle.py` copies and both `stall_rule.py` files. These modules are designed to be copied to and run on another machine, where `paths.py` does not exist. The current loader would stop with an error there, so they need a fallback design that Drayden should discuss first. `jobs/continuity/between_calls.py` and `tests/test_continuity.py` mention the root only in documentation, so they need no change.

**Checks.** The `--help` output of `archive_call.py` and `context_map.py` is identical to the backed-up versions. For `build_digest.py`, it is identical apart from the program name and line wrapping. `build_digest.py --stdout` writes nothing, and its output was byte-identical between the old and new versions (9,437 bytes). For `epicenter.py`, the only difference is a new `open` subcommand, which another session added at 2:14 PM on top of this conversion. The `--help` of `call_start_watcher.py` and `seal_buffer.py` (both unchanged after the rollback) exits with code 0.

**Note.** `epicenter.py` now contains that other session's 2:14 PM change. Restoring `epicenter.py` from its `-1406-pre-paths` backup would therefore remove that change. To undo this conversion, edit back the four snippet lines and the `MEM` line instead.

**Still to do after the call.** Rerun P3, run P4, acknowledge the changed tracked files (`archive_call.py`, and later `interruption_pass.py`, `pinned_layer.py` and `self_heal_log.py`) in the self-heal log, and decide how the portable modules should handle a missing `paths.py`.

## 2026-11-24, 2:13 PM to 2:19 PM MST: Mid-call snapshot helper and epicenter open/close snapshot (fixes 1 and 2)

**Approval.** Drayden approved building diagnosis fixes 1 and 2 at 2:07 PM MST on 2026-11-24 (message t2571u: "Build it the way you want to build it"). Fix 3 (audio-pipe) was not built.

**Purpose.** On call 870460f1, mid-call PC snapshots never arrived even though `pc_snapshot_due.json` was written, and the epicenter buffer was never opened for the new call, so close refused because the live file was still the closed 40e5bfba snapshot. This build adds a box-side helper that honors the due flag without talking to the PC, and an epicenter open/close-and-package path so the next call is not pointed at 40e5bfba.

**Toggles (defaults and live config all OFF).** Nothing new is active on a live call until Drayden okays it after the build. The anti-interruption scaffold live config was not edited; official suites used the `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` environment override only.

| Toggle | Live file | Default | Live | When on |
|---|---|---|---|---|
| `snapshot_due_helper_enabled` | `jobs/closeout-buffer/config.json` | false | false | `snapshot_due_helper.py check` may exit 2 and list the parent PC steps; `ingest` acknowledges the due flag only after a successful box-side ingest. |
| `epicenter_open_at_notify` | `jobs/call-start-watcher/config.json` | false | false | After a successful `start_buffer.sh` on the notify path, run `epicenter.py open --call <call8>`. No turn is added. |
| `epicenter_package_snapshot_at_close` | `jobs/epicenter-lifecycle/config.json` | false | false | Close-out runs `close_and_snapshot.py <call8>`: close only a matching buffer and package `snapshot_<call8>.txt`; a mismatch records a gap and does not close the wrong buffer. |

**Toggle dependency.** `mid_call_pc_snapshots` stays ON and is what writes due flags; the helper only honors them when its own toggle is on. The three new toggles are independent of each other and of the scaffold. The useful pair, once approved, is open-at-notify plus close-and-snapshot. Full analysis: `reviews/midcall-helpers-2026-11-24/TOGGLE_ANALYSIS.md`. Exact enable steps: `reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`.

**Backups (taken first, 2:13 PM MST).** `/workspace/iris/reviews/midcall-helpers-2026-11-24/pre-edit-copies/`, including `CHANGELOG.md`, `epicenter.py`, `epicenter_README.md`, `tests/test_epicenter.py`, `jobs/closeout-buffer/config.json`, `icb_lib.py`, `pc_snapshot_steps.md`, `README.md`, and `jobs/call-start-watcher/config.json`, `call_start_watcher.py`, `tests/test_call_start_watcher.py`, `README.md`.

**Change (live code and configs were already written at 2:13–2:15 PM MST, before call 08ff8c7d started at 2:16; they were left as-is during that call, with all new toggles OFF).**

1. `jobs/closeout-buffer/snapshot_due_helper.py` (new). Box-side only. `check` / `ingest`. Never calls ListMachines, never runs `archive_stage.py`, never talks to the PC, never touches IrisCall, never kills or restarts capture. Acknowledges `pc_snapshot_due.json` only after ingest status is `accepted`. When the toggle is off, `check` exits 0 even if a due flag is present, and `ingest` is refused. The parent command, once enabled, is `python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py check --call <call8>` (exit 2 = due), then the existing ListMachines + `archive_stage.py` + CopyToBox steps, then `... ingest <call8> <zip>`. Off the spoken turn path.
2. `epicenter.py`: new `open --call <call8>` command. Starts a live buffer for that call without adding a turn. Idempotent if already live for that call. A different call is ledger-pointed and replaced.
3. `jobs/call-start-watcher/call_start_watcher.py`: after a successful buffer start on the notify path (and on a later notify if the buffer was already started), optionally opens the epicenter. Skipped entirely when the toggle is off. Not invoked when `start_buffer.sh` fails.
4. `jobs/epicenter-lifecycle/close_and_snapshot.py` (new): close-out helper described above. When the toggle is off, diagnosis only; no writes.
5. Docs: `pc_snapshot_steps.md`, closeout-buffer and call-start-watcher READMEs, `epicenter_README.md`, and the reviews notes above.
6. `icb_lib.py` default_config gained `snapshot_due_helper_enabled: False` only. The due-flag writer was not changed.

This build does not touch IrisCall, does not run anything on the PC, and does not change audio-pipe (fix 3). `MEMORY_BOOTSTRAP.md` was not changed. Per-turn `epicenter.py turn` is still not auto-wired into the live voice loop. `hot/epicenter.md` was not written (still the closed 40e5bfba buffer, sha256 e9c069dc…, 641 B, 1:31:45 AM MST November 23).

**Tests.** On and off behavior is covered for both fixes: `jobs/closeout-buffer/tests/test_snapshot_due_helper.py` (9), additions in `tests/test_epicenter.py` (5 `open` cases), `tests/test_close_and_snapshot.py` (5), and four new cases plus off-path checks in `jobs/call-start-watcher/tests/test_call_start_watcher.py`. Target tests all passed before the official suites.

**Official suites** (`reviews/tree-cleanup-2026-11-24/run_suites.py`, all 21 suites, both scaffold positions through the environment override only; logs in `reviews/midcall-helpers-2026-11-24/logs-tog1/` and `logs-tog0/`). Compared with the post-paths-constant baseline (`reviews/paths-constant-2026-11-24/post/logs-p1/`, which matches the stated 1,609 run / 5 fail / 2 skip on, and 1,609 run / 58 fail / 5 errors / 2 skip off):

| Position | Baseline | After this build |
|---|---|---|
| On (1), 2:17:02 to 2:17:56 PM MST | 1,609 run, 5 fail, 0 errors, 2 skipped | 1,641 run, 5 fail, 0 errors, 2 skipped |
| Off (0), 2:18:11 to 2:19:06 PM MST | 1,609 run, 58 fail, 5 errors, 2 skipped | 1,641 run, 58 fail, 5 errors, 2 skipped |

The +32 run count is only the new tests: closeout-buffer 12→21, call-start-watcher 33→46, top-level 162→172 (all passing in both positions). The failing test names are identical to the baseline in both positions. No new failure. No rollback.

Top-level tests: 172 run, OK, in both positions (the previous 162 plus the 10 new epicenter `open` and close-and-snapshot tests).

**During call 08ff8c7d (started 2:16 PM MST).** The closeout-buffer watcher for that call was left running. No process was restarted or killed. After the call was known to be live, no further edits were made to watcher, closeout-buffer, epicenter, seal/stop, or config files. The new behavior stayed toggled OFF and inert. This CHANGELOG entry was staged at `reviews/midcall-helpers-2026-11-24/CHANGELOG_ENTRY.md` and is to be appended to `CHANGELOG.md` after hangup (another session wrote a 2:03–2:20 PM paths-batch note at the end of the file during the same window).


## 2026-11-24, 2:50 PM to 3:07 PM MST: paths.py post-call batch finished (P3 rerun, P4, self-heal acknowledgements)

**Purpose.** This entry finishes the project-root constant work that was paused at 2:20 PM when call 08ff8c7d started. That call ended at 2:49 PM, and its closeout-buffer watcher had stopped. Drayden then approved finishing the batch.

**Baseline.** A fresh baseline was taken at 2:51 PM with the official runner (`reviews/tree-cleanup-2026-11-24/run_suites.py`). With the scaffold toggle at 1, 1,641 tests ran, with 5 failures, 0 errors and 2 skips. With the toggle at 0, 1,641 tests ran, with 58 failures, 5 errors and 2 skips. This matches the figures in the approval.

**Batch P3 (2:55 PM).** These 7 files were converted, 35 literals in all: `jobs/closeout-buffer/icb_lib.py`, `ingest_pc_partial.py`, `seal_buffer.py`, `watcher.py` and `tests/test_icb.py`, and `jobs/call-start-watcher/call_start_watcher.py` and its test. Each file was backed up first as `*.backup-2026-11-24-1455-pre-paths`. Both scaffold positions matched the baseline exactly, with no new failure.
- `epicenter.py open` is still present and its help runs. It was not restored from the 1406 backup.
- The notify hook in `call_start_watcher.py` (`epicenter_open_at_notify`) is still present.
- The three capture-fix flags are still OFF: `snapshot_due_helper_enabled`, `epicenter_open_at_notify` and `epicenter_package_snapshot_at_close`.

**Batch P4 (3:00 PM).** These 4 files were converted, one literal each: `jobs/self-heal/selfheal.py`, and `jobs/base-agent/interruption_pass.py`, `pinned_layer.py` and `self_heal_log.py`. Each was backed up first as `*.backup-2026-11-24-1500-pre-paths`. Each file's `--help` exits 0. Both scaffold positions matched the baseline exactly, with no new failure.

**Self-heal log (3:06 PM).** Four of the converted files are tracked by the self-heal log. That log flags any change to a tracked file that has no log entry, so each change was logged with `self_heal_log.py acknowledge` as SH-20261124-003 to -006 (`archive_call.py`, `interruption_pass.py`, `pinned_layer.py`, `self_heal_log.py`). The log and tracked list were backed up first (`*-1506-pre-paths`). The chain verifies (15 entries), and `check` passes. For the first three files, the old baseline hash already differed from the pre-paths backup. That means each had an earlier unlogged change, which had been flagged before today. Each entry says so. The diff in each entry covers only the paths change, so those earlier changes are still unexplained, even though acknowledging re-baselined the files.

**Not changed.** The 9 portable modules that are meant to run on the PC stay untouched, as approved. No process was started, stopped or restarted. No new call started during the work: the voice-calls folder's newest file was still the 08ff8c7d record at every check.

## 2026-11-24, 3:42 PM to 3:53 PM MST: paths.py for the 9 formerly PC-held scripts, batch P5 rolled back, stopped

**Purpose.** This batch was meant to convert the nine scripts that had been held back as "PC-held", now that IRI-32 found they are box-only. Drayden approved it on call 69468a95. The method is the same as before: back up each file first, then run the official runner in both scaffold positions and compare against a fresh baseline. The scaffold stays OFF.

**Baseline (3:45 PM).** With the toggle at 1: 1,641 tests run, 5 failures, 2 skipped. With the toggle at 0: 1,641 run, 58 failures, 5 errors, 2 skipped.

**Held while call 69468a95 was live (not edited).** These are the files the live call path loads:
- `post_interaction_capture.py` is imported by `epicenter.py` and `archive_call.py`.
- `observable_log.py` is imported by `archive_call.py` at hangup.
- `perception/perception_flag.py` is imported by `epicenter.py` and `post_interaction_capture.py`.
- `ai-memory/digest_lib/perception_flag.py` is imported by `build_digest.py` at close-out.
- `jobs/base-agent/scaffold_toggle.py` is imported by `pinned_layer.py`, which runs at call start, and by `interruption_pass.py`.

**Batch P5 (3:48 PM, rolled back at 3:50 PM).** P5 converted the four copies that no call-path script imports:
- `jobs/anti-interruption-toggle/src/scaffold_toggle.py`
- `jobs/base-agent/staged-stall-rule/scaffold_toggle.py`
- `jobs/base-agent/staged-stall-rule/stall_rule.py`
- `jobs/base-agent/stall_rule.py`

Each file was backed up first as `*-1548-pre-paths`. The batch added one failure in both scaffold positions: `test_scaffold_toggle.TestMasterToggle.test_missing_file_defaults_on`. That test copies `scaffold_toggle.py` into a temporary folder and imports it there. The paths.py loader finds no project root above that folder, so the import stops with `StopIteration`. This shows that these modules are expected to keep working when copied away from the project. Under the rule "any new failure means revert that batch and stop," all four files were restored from their backups (each confirmed byte-identical to its backup), and work stopped. No further files were converted after the call ended at 3:51 PM.


**What these modules need (for Drayden to decide).** The nine portable modules need a loader that does not stop when `paths.py` cannot be found. One option is to fall back to the module's own lookup chain, for example `MASTER_PATH = None` and a search of the config folder, as the `base_agent_beta` copy already does. That is a design change to the toggle and perception modules, not a value-identical path swap, so it should be discussed before it is built.

## 2026-11-24, 3:54 PM to 4:08 PM MST: paths.py fallback loader for the 9 portable modules (Drayden, t2607u)

**Purpose.** The 3:48 PM attempt to convert these modules was rolled back. It failed because a module copied outside the project could no longer import: the paths.py loader found no project root above the copy and stopped with an error. Drayden asked for the approach judged best, and the decision was a fallback loader. Each module now asks `paths.py` for the project root first. If `paths.py` cannot be found above the file, or cannot be loaded, the module falls back to its own folder or config search, the way the `base_agent_beta` copy already does. Inside the project the values are exactly the same as before.

**Terms.** A *fallback loader* is a small function, `_iris_project_root()`. It returns the project root from `paths.py`, or `None` instead of raising an error. A *portable module* is one that is expected to keep working when copied out of the project, for example by a test into a temporary folder.

**Files converted (all 9, at 3:55 PM).** Each file was backed up first as `*.backup-2026-11-24-1555-pre-paths`. Before each file, the script checked that no call was live: no closeout-buffer watcher running, no live session in `ai-memory/closeout-buffer/_auto/current.json`, and no new voice-call record. No call started during the work.
- The three `scaffold_toggle.py` copies (`jobs/anti-interruption-toggle/src/`, `jobs/base-agent/`, `jobs/base-agent/staged-stall-rule/`): outside the project, `MASTER_PATH` becomes `None`. The existing `config/` folder search then decides the value, exactly as in the `base_agent_beta` copy.
- The two `stall_rule.py` copies (`jobs/base-agent/`, `jobs/base-agent/staged-stall-rule/`): outside the project, the default ledger is `stall_events.jsonl` beside the file. A stray copy therefore never writes into the live memory folder. The `STALL_LEDGER` override still wins.
- The two `perception_flag.py` copies (`perception/`, `ai-memory/digest_lib/`): outside the project, `MASTER_PATH` is the sibling `perception_split.json`. That file was already the last place the module looked.
- `post_interaction_capture.py` and `observable_log.py`: outside the project, the default folder is `ai-memory/warm` or `ai-memory/observable` under the module's own folder. The `IRIS_WARM_DIR` and `IRIS_OBS_DIR` overrides still win.
- Inside the project, all 9 constants were checked and equal their old values.


**New tests.** `tests/test_paths_fallback.py` adds 6 tests, each covering all 9 modules:
- In place, the module uses `paths.py`.
- Copied outside the project, it falls back.
- Copied into another project that has its own `paths.py`, it uses that root.
- With a `paths.py` that raises an error, it falls back.
- A scaffold copy outside the project finds `config/` through the folder search.
- A perception copy outside the project uses its sibling file.

**Tests (official runner, both scaffold positions, compared with the 3:45 PM baseline).**
- After the conversion, before the new tests were added: toggle 1 gave 1,641 run, 5 failures, 2 skipped. Toggle 0 gave 1,641 run, 58 failures, 5 errors, 2 skipped. This is an exact match to the baseline, with the same failing tests. `test_missing_file_defaults_on` passes in both positions.
- With the new tests: toggle 1 gave 1,647 run, 5 failures, 0 errors. Toggle 0 gave 1,647 run, 58 failures, 5 errors. The failing tests are the same as the baseline, and the top-level tests pass 178 of 178.
- One intermediate run (p6t, about 4:00 PM) showed an import error in `test_hot_overflow` in the toggle-1 pass only. The cause was a transient `SyntaxError` in `hot_tables.py`, which another session's close-out was writing at 3:59:46 PM. That file is not part of this change, it compiles now, and the full rerun (p6t2) was clean in both positions.

## 2026-11-24, 4:08 PM to 4:16 PM MST: Pre-build cleanup pass; no approved item remained, so nothing was removed (message t2609u)

**Approval.** Drayden gave the go at 4:07 PM MST (message t2609u) to run the cleanup ahead of the clean build. The pass was limited to the approved cleanup plan (`reviews/Backup_Cleanup_Plan_2026-11-24.md` and the copy-based retention section of `ai-memory/RETENTION_POLICY.md`) and the code-review cleanup items already decided.

**Purpose.** Before the clean build, carry out any approved cleanup item that was still outstanding, archiving and verifying before any removal.

**Live-call checks.** Before each step, three conditions were checked: no closeout-buffer or call-start watcher running, no live session in `ai-memory/closeout-buffer/_auto/current.json`, and no new voice-call record. All checks were clear from 4:10 PM to 4:16 PM MST. The newest record remained call 69468a95, which ended with a hangup. No process was started, stopped, or restarted.

**Result: nothing was removed or archived, and no archive was built.** Every approved item was already complete. The on-disk state was confirmed:
- **673 scattered backups:**
  - The archive `backups/iris-scattered-backups-archive-2026-11-24.tar.gz` is present, and its sha256 matches the recorded value.
  - Of the 673 originals, 672 are absent. The one present path, `ai-memory/hot/context_map.json.prev`, is a new rolling file that live tooling rewrote at 3:57 PM MST. Its hash differs from the archived member, so it was left in place.
- **Ten feature snapshot folders:** archived and absent from `backups/`. `archive/feature-snapshots-2026-11-24.tar.gz` matches its recorded sha256.
- **Stray `iris_snapshot` backup (Decision 7):** absent from the root. Its archive matches its recorded sha256.
- **Retention rule (Decision 1):** written down. The 136 listed `__pycache__` folders were deleted at 11:26 AM MST.

**Skipped, because they are not clearly approved:**
- **Today's backup copies beside live files.** There are 190 dated November 24, a standing keep under retention rule 1. A rough read-only count found about 108 copies (3.8 MB) that a newest-three and first-of-day rule would thin if November 24 copies were not exempt. Thinning them needs Drayden's decision to lift rule 1, plus the archive-then-separate-go-ahead step of rule 13.
- **Nine `__pycache__` folders** regenerated since 11:26 AM MST (about 240 KB, including `jobs/closeout-buffer/` and `ai-memory/digest_lib/`). Rule 11 allows deletion only with explicit approval, and the earlier approval covered the listed 136 folders.
- **Forty close-out folders (November 18 to 20).** Rule 7 keeps them inside the seven-day window, which has not yet passed.
- **Deferred by instruction:** the Stage 7 folder layout, the Stage 8 live-loop items, the anti-interruption `.venv`, any scaffold change (it stays off), and the `/workspace/opentrain` symlink, which is still present.

**Tests (official runner `reviews/tree-cleanup-2026-11-24/run_suites.py`, `ANTI_INTERRUPTION_SCAFFOLD_ENABLED` override only, `XAI_API_KEY` unset).** Logs are in `reviews/pre-build-cleanup-2026-11-24/`. Both positions match the 3:45 PM MST baseline plus the 6 fallback tests exactly, so nothing regressed and no restore was needed.

**Not touched:** raw transcripts, `SUMMARIES.md`, the PC, OneDrive, USB D, IrisCall, capture, the live scaffold configuration, and the call-path files.

CHANGELOG backup: `CHANGELOG.md.backup-2026-11-24-1615-pre-prebuild-cleanup`.

## 2026-11-24 5:01 PM MST: Stage 7 trunk layout applied (clean build)
- Approved by Drayden on call 5e743237 (4:34 PM and 4:36 PM): Stage 7 rolled into the clean build, with no further approval gates, and executed between calls after a clean scratch dry run.
- Compatibility links were left at every old path. Their later removal needs the reference rewrite listed in MOVE_PLAN.md and a check of routine prompts.
- Verify: CLEAN. Scaffold on: 1647 run, 5 fail, 0 errors. Scaffold off: 1647 run, 58 fail, 5 errors (identical to baseline). 599 refs checked, 0 stale.
- Backup: /workspace/backups-stage7-2026-11-24-165923.tar (8451 entries, sha256 a819b9d989f8cd5c...). Rollback: stage7_rollback.sh.
- Also logged: the 5e743237 close-out changed hot_tables.py at 4:42 PM (22,407 to 22,401 B) without leaving a side backup.
- Out of scope: the close-out driver, the usage report, the status script, Stage 8 and the scaffold.

## 2026-11-24 5:21 PM to 5:23 PM MST: Stage 7 compatibility links retired (reference rewrite)
- Approved by Drayden in chat at 5:03 PM (rewrite the link-dependent references, then remove the links), run between calls.
- Kept 8 root links plus /workspace/opentrain: archive_call.py and build_portable_self.py (hangup routine and PC scripts and notes), epicenter.py (the per-turn call rule in standing memory), and hot_tables.py, context_map.py, daily_catchup.py, check_calls.py and call_gap_check.py (routines whose prompts could not be read from here). HOT_START.txt was left as is: its 5 lines name kept links, and it is at 12,934 of 13,000 bytes.
- Verify: CLEAN. Scaffold on: 1647 run, 5 fail, 0 errors. Scaffold off: 1647 run, 58 fail, 5 errors. Top level: 178/178 (identical to baseline, suite by suite). Sweep: 0 live references to a removed link. All 29 call-path checks pass, 0 broken links.
- Backup: /workspace/backups-stage7-linkrm-2026-11-24-172118.tar (8565 entries, sha256 fa3a992b16671b3e...). Per-file backups and the journal are in reviews/stage7-link-removal-2026-11-24/apply-2026-11-24-172118/. Rollback: linkrm_rollback.py (file level) or linkrm_tar_restore.sh (whole tree).

## 2026-11-24 5:30 PM to 5:47 PM MST: Close-out driver (E-1) and overflow search (E-2), shipped OFF (roadmap Decision 7, D-07)

**Approved.** Drayden approved this build in chat at 5:05 PM MST (t2623u). The two close-outs will run side by side on the next 2 or 3 calls (t2624u, t2626u). The build was run between calls. It started after the Stage 7 link removal reported CLEAN (5:23 PM).

- **Added `core/closeout.py`.** `run <call8> --notes notes.md` does every mechanical close-out step, in the order taken from the manual close-outs of 5e743237, 69468a95 and 08ff8c7d:
  - preflight and backups, then the relay dump
  - SUMMARIES addenda, the SUMMARIES block through `archive_call.py summary`, and the relay pointer
  - the close flag
  - Wins, overflow add, where_we_are, present_shape, LAST_CALL_RECAP, the journal, observations and warm
  - the HOT_START build, then **epicenter close**, then **build_digest.py (last write)**
  - verify: digest-check, core_gate check, unclosed_calls, hot_tables check, context_map verify, self_heal check, plus its own checks (append-only prefixes, raw transcripts unchanged, close flag, digest name, the HOT_START cap)

  Other subcommands are `compare` (side by side against a manual close-out folder), `deps` and `template`.
  - An epicenter that still holds an older call is recorded as a GAP and does not fail the run.
  - It refuses to run for real when the close-out buffer watcher or an app call record shows a live call for a different call.
  - No usage report or status script was built. Nothing was wired into the live voice loop.
- **Added `hot_tables.py overflow find <words> [--any]`.** It is read-only and prints only the HOT_OVERFLOW.md blocks that match. Backup: `core/hot_tables.py.backup-2026-11-24-1731-pre-overflow-find`. hot_tables.py is not in the core-file manifest, so `core_gate.py` cannot queue it; `core_gate.py check` PASSes before and after.
- **Added toggle `config/closeout_driver.json`, enabled=false.** With the toggle OFF:
  - a live run is refused before anything is written, including the event log
  - shadow runs (`--scratch`, or `--root <copy> --shadow`) work, and they write only to their copy
  - the manual close-out is unchanged
- **Added docs and tests.** Docs: `jobs/closeout-driver/README.md`. Tests: `tests/test_closeout_driver.py` (19 tests).
- **Suites (run_suites.py).**
  - Scaffold on: 1666 run, 5 fail, 0 errors.
  - Scaffold off: 1666 run, 58 fail, 5 errors.
  - Top level: 197/197.
  - Against the baseline (1647/5/0, 1647/58/5, 178/178), the only change is +19 new passing tests at the top level. Every other suite is identical.
- **Dry run on a scratch copy.**
  - The test used already-closed call 5e743237, with notes rebuilt from its outputs and the tree reset to its pre-edit copies.
  - Result: OK-WITH-GAPS, with one GAP (epicenter still holds 40e5bfba, the same gap the manual close-out recorded).
  - All 13 compared artifacts MATCH the manual result after stamps are normalized. HOT_START is 12,934 B and the digest is 8,083 B on both sides.
  - It took about 2 seconds, and no live file was written.
  - Evidence: `reviews/closeout-driver-2026-11-24/`.

## 2026-11-24, 5:57 PM to 6:01 PM MST: Redundant backups, scratch copies, and Stage 7 archives removed (voice call f6b18054)

**Approved.** Drayden asked on voice call f6b18054 at 5:56 PM MST to delete the listed redundant files, keeping only what is needed and losing nothing active. He accepted that deleting the two Stage 7 archives means today's folder move can no longer be rolled back in a single step.

- **Removed.** Manifest: `reviews/redundant-cleanup-2026-11-24/DELETE_MANIFEST.md`. Ordinary `rm`, no secure wipe.
  - Group A: 68 loose top-level backup copies (2,083,382 bytes). 29 CHANGELOG.md.backup-* files, 1 Phone AI Setup.txt backup, and 38 dated script backups. Every original was confirmed intact in `core/` (or at the root for CHANGELOG.md and Phone AI Setup.txt) before deletion.
  - Group B: 2 practice copies, 350,329,794 bytes. `/workspace/stage7-scratch` (142,981,808 bytes) and `/workspace/closeout-scratch/5e743237-dryrun` (104,285,225 bytes). `/workspace/closeout-scratch/96bf4d05-20261124-175538` was left in place.
  - Group C: 6 Stage 7 archive files, 4,027,781,489 bytes. `backups-stage7-2026-11-24-165923.tar` and its `.sha256`; `backups-stage7-linkrm-2026-11-24-172118.tar`, its `.sha256`, the `-memory-index.tar`, and its `.sha256`.
  - Combined: 74 files + 2 directories, 4,380,194,665 bytes (4.08 GiB) apparent. Filesystem free space rose by 4,319,887,360 bytes (4.02 GiB).
- **Rollback note.** `stage7_rollback.sh` and `linkrm_tar_restore.sh` can no longer do a one-step whole-tree restore, because their tarballs are gone. File-level link-removal rollback still works.
- **Verification.** Before and after: `core_gate.py check` PASS (7 box hashes match). Top-level suite 197/197. After deletion: 0 broken symlinks under `/workspace/iris` (`find -xtype l`). Compatibility links still resolve. No Git. No IrisCall or live voice process was touched.
- **CHANGELOG backup** (not at the root): `reviews/redundant-cleanup-2026-11-24/CHANGELOG.md.pre-redundant-cleanup`.

## 2026-11-24 6:26 PM MST: Open build list item 4 removed
At Drayden's direction (call 83465010, 6:26 PM), removed item 4 (sequential contexts and continuity across conversations) from the Open build list in jobs/base-agent/BUILD_NOTES.md; he regards it as a high-level idea, not a build item. The full entry earlier in BUILD_NOTES.md and wish list item 1 are unchanged. Backup: BUILD_NOTES.md.backup-2026-11-24-1826-pre-item4-removal.

## 2026-11-24, 6:23 PM to 6:26 PM MST: Pre-merge parity check practice put in place (voice call 83465010)

**Approved.** Drayden approved the build of Open build list item 2 on voice call 83465010 at 6:23 PM MST. The practice was put in place only. The check itself was not run.

- **Added** `jobs/base-agent/parity-check/PROCEDURE.md`, `GAP_TABLE_TEMPLATE.md`, and `MERGE_PATH_CHECKLIST.md`. The procedure defines the terms, the three sort categories, the presence classes taken from the November 17, 2026 audit method, the order (audit, decide, integrate), the inputs and outputs, and the rule that Drayden decides each gap and nothing changes automatically. The template copies that audit's table shape and adds the decision columns. Ease: easy. Value: high. Base framework practice.
- **Merge-path checklist.** No general merge-path checklist existed. The only earlier merge-path document was the one-time wiring order in `proposals/Iris_Integration_Deployment_PROPOSAL_2026-11-17.md`. The new checklist lives with the practice. A dated addendum was appended to that proposal; the November 17 steps were not rewritten.
- **Updated** `jobs/base-agent/BUILD_NOTES.md` item 2 to record that the practice is built, with the date, the call, and the file paths. The rating is unchanged.
- **Backups.** `jobs/base-agent/BUILD_NOTES.md.backup-2026-11-24-1825`; `proposals/Iris_Integration_Deployment_PROPOSAL_2026-11-17.md.backup-2026-11-24-1825`; `reviews/parity-check-2026-11-24/CHANGELOG.md.pre-parity-check`.
- **Not done.** The check was not run. No core file was changed. No Git. The live call, capture, and the audio-copy job were not touched.

## 2026-11-24, 6:25 PM to 6:32 PM MST: Speaker-attribution design package staged (voice call 83465010)

**Approved.** Drayden approved staging build-list item 3, speaker attribution on a shared device, on voice call 83465010 at 6:25 PM MST. Preparation only. No production code. Nothing was shipped or sent.

- **Added** `branches/base-agent-beta/update-staging/` as a placeholder for pre-split base-branch update packages, with `combined-update-pending/speaker-attribution/` holding `DESIGN_NOTES.md`, `HONESTY_RULE_SPEC.md`, `TEST_PLAN_OUTLINE.md`, `EPICENTER_ALIGNMENT.md`, and README files. Every document is marked not built and not shipped. Design and tests still require Drayden's agreement before any code path exists.
- **Not done.** No production code. The test plan was not turned into tests and was not run as a check. The live third-branch package, the live call, capture, and other running jobs were not touched.

## 2026-11-24 6:33 PM MST: Open build list item 4 added (rationale comments and ADRs)
At Drayden's direction (call 83465010), added item 4 to the Open build list in jobs/base-agent/BUILD_NOTES.md: rationale comments and short decision records for core changes, going forward plus a retroactive pass, packaged as its own batch for the next build. Not started. Backup: BUILD_NOTES.md.backup-2026-11-24-1833-pre-adr-item.

## 2026-11-24 7:24 PM MST: IrisCall deletion halted; capture-venv migration plan written, not executed (call 83465010)
During call 83465010 Drayden ordered IrisCall deleted. Iris started to remove it, then stopped: GrokBot Call Capture is running on IrisCall's .venv and Whisper model (three live processes, including that call; five path files plus the HKCU Run key "GrokBot Call Capture Watcher"). Nothing was deleted. A transcript safety zip was written at `%TEMP%\iriscall-memory-2026-11-24.zip` on the PC. The migration plan is at jobs/capture-venv-migration/PLAN.md (PLAN ONLY, drafted 6:41 PM MST during the call). It is not executed. IrisCall must not be deleted until capture has its own environment, a real test call passes, and Drayden says so. At hangup he said he wants to think about how to proceed. This close-out did not run the plan and did not delete IrisCall.

## 2026-11-24 7:26 PM MST: close-out driver turned ON
At Drayden's decision (chat, 7:18 PM), after side-by-side tests 1-3 all MATCHED 13/13. config/closeout_driver.json enabled=true; backup closeout_driver.json.backup-20261124-1926-pre-on. Manual side-by-side close-outs end.

## 2026-11-24, 10:01 PM to 10:09 PM MST: Cognitive-architecture Findings 1, 3 and 7 built, shipped OFF (voice call 8d6121ae)
**Approved.** Drayden approved Findings 1, 3 and 7 of the wish list's "Cognitive architecture findings" for build at about 10:00 PM MST on call 8d6121ae. Findings 2, 4, 5, 6, 8, 9 and 10 are deferred, with no build without a talk first. None of them was built.

**Added (new files only).**
- `jobs/cognitive-arch/activation.py`:
  - **Finding 1: ACT-R base-level activation** computes the memory weight. The formula is B = ln Σ (D_j+1)^-0.5 over each use or anchor, then D_eff = e^(-(B+S)/0.5) − 1, weight = (1+2·I_eff)/(1+D_eff), and a retrieval threshold of A ≥ ln(1/5).
  - It keeps the existing distance D, the 90-day importance half-life, and the steps from focus with the HIGH/MID override.
  - With one use and no spreading, it reproduces `memory_weight.assess()` exactly.
  - **Finding 3: spreading activation.** S_i = Σ (W/n)·max(0, 2 − ln fan_j) over the focus cues, capped at 1.0. It also supports cross-links from memories already in focus, and `primed()` ranks what the recall trigger should look up first.
- `jobs/cognitive-arch/surprise.py`, **Finding 7: prediction error.** Each call line is scored against a smoothed unigram model of the prior record (earlier SUMMARIES blocks and relay dumps). The model updates as the call goes. The score combines surprisal, novelty, and expectation-violation markers, weighted by line length. The most surprising lines are marked "must keep", and an audit lists the ones a summary does not cover.
- `jobs/cognitive-arch/adapter.py`: a read-only bridge to memory_weights.json, topics_index.json, MANIFEST, SUMMARIES.md and relay dumps. Its CLI commands are `status`, `weights`, `prime`, and `audit`, and all of them only print. `live_assess()` and `summary_keep_check()` are the seams for a future hook. With the toggle off, they return the existing result or None.
- `jobs/cognitive-arch/cognitive_arch_toggle.py`, `jobs/cognitive-arch/README.md`, and `config/cognitive_arch.json`. The config has `enabled: false` and all three finding flags false. The env override is `COGNITIVE_ARCH_ENABLED=1|0`, and a missing config means off.
- `tests/test_cognitive_arch.py`: 32 tests.

**Not changed.** memory_weight.py, between_calls.py, memory_focus.md, HOT_START, closeout.py, SUMMARIES.md and the live voice loop were not touched. Nothing is wired in. No core file was touched, and `core_gate.py check` PASS shows 7 of 7 hashes matching.

**Tests.** The official runner was used with the scaffold at 0 (its current setting). Results are in `reviews/cognitive-arch-2026-11-24/suites/`.
- Baseline at 10:01 PM: 1,666 run, 58 fail, 5 errors, 2 skipped.
- After the build at 10:07 PM: 1,698 run, 58 fail, 5 errors, 2 skipped.
- The failing tests are identical to the baseline. The 32 new tests all pass, and the top-level suite passes 229 of 229.

**Backup.** `CHANGELOG.md.backup-20261124-2207`. No other existing file was edited.

## 2026-11-24, 10:16 PM to 10:26 PM MST: Thinking box v1 plumbing built, shipped OFF (voice call 8d6121ae)
**Directed.** Drayden directed the build of version 1 of the thinking box (awareness bubble) at about 10:15 PM MST on call 8d6121ae. The scope is plumbing only: a scheduler, a perception window, and a handoff point. At 10:21 PM MST he changed the heartbeat control to beats per minute, with a default of 66 BPM that can be changed without a restart. The box was built on Iris's computer, where the turn data and summary files live. Drayden's PC was not touched.

**Added (new files only).**
- `jobs/thinking-box/thinking_box.py`, the module and CLI:
  - A separate process with a clock-driven heartbeat. The default is 66 BPM (about 0.909 s per beat), clamped to 1 to 600 BPM. The config is reread about every half second and applied on the next beat.
  - Each beat reads new live turns from both sides (voice-monitor `live-capture/day-*.jsonl`), finished call files (`voice-calls/call-*.json`, full spoken turns), new MANIFEST pointers, and changed summary files (SUMMARIES.md, CLOSEOUT_NOTES.md, HOT_START.txt, memory_focus.md, where_we_are.md, present_shape.md, near_field_digest.txt, epicenter.md, standing_goals.md).
  - Byte offsets, seen-sets, and size/mtime cursors keep anything from being counted twice or dropped.
  - Idle beats are stat-only. They read nothing, write nothing, print nothing, and log nothing.
  - The perception window is bounded, newest first: 200 turns, 20,000 characters per turn, and 400,000 characters in total, plus the summary context.
  - The handoff point is `handoff/perception_snapshot.json` together with `read_snapshot()`, which is read-only and has no reader yet. `ping_turn()` is the call a future turn loop could make when a turn starts.
  - Preemption: a watcher thread checks every 0.25 s for any of these:
    - new live-capture bytes,
    - a new call file,
    - a search-index write,
    - a `run/TURN` ping,
    - the `run/FREEZE` sentinel.
  - State is crash-safe: temp file, fsync, atomic rename, folder fsync, and a `state.prev.json` fallback. A pid file and a flock prevent a second copy, and the debug log rotates (256 KB × 3).
  - It makes no model, API, or network calls and uses the standard library only.
- `jobs/thinking-box/tbox.py`, the short command. `bpm` shows the setting, and `bpm 66`, `bpm +10`, and `bpm -10` change it with an atomic config write, clamped and logged. It also has `status`, `freeze`, `thaw`, and `ping`.
- `jobs/thinking-box/start.sh`, `jobs/thinking-box/stop.sh`, and `jobs/thinking-box/README.md`.
- `config/thinking_box.json`: `enabled: false`, `beats_per_minute: 66`. The env override is `THINKING_BOX_ENABLED=1|0`, and a missing config means OFF.
- `tests/test_thinking_box.py`: 27 tests.

**Smoke run (10:22 to 10:24 PM MST, real sources read only, scratch state under `reviews/thinking-box-2026-11-24/smoke/`).**
- At 66 BPM over 60 s, the process used 0.11 s of CPU (0.18% of one core) and about 25.7 MB of memory.
- A turn ping froze it in 0.05 s.
- When a simulated turn was appended to a scratch copy of today's live-capture file, the box froze in 0.20 s, resumed after the 3 s quiet period set for the smoke run, and ingested the turn exactly once.
- While the sentinel was held, 0 beats were committed.
- Nothing was printed. Both processes were stopped (exit 0), and the box is left stopped with the toggle OFF.

**Tests.** The official runner was used with the scaffold at 0. Results are in `reviews/thinking-box-2026-11-24/suites/`.
- Baseline at 10:16 PM: 1,698 run, 58 fail, 5 errors, 2 skipped.
- After the build at 10:25 PM: 1,725 run, 58 fail, 5 errors, 2 skipped.
- The failing tests are identical to the baseline.

**Not changed.** Live calls, the voice loop, HOT_START, closeout.py, SUMMARIES.md, and the raw transcripts were not changed. No core file was touched, and `core_gate.py check` PASS shows 7 of 7 hashes. The wish list's thinking box entry got a dated decision note.


## 2026-11-24 10:30 PM MST: thinking box quiet wait shortened

## 2026-11-24, 10:31 PM to 10:43 PM MST: Thinking box quiet-down, Drayden-only triggers, turned ON (voice call 8d6121ae)
**Directed.** On call 8d6121ae Drayden gave three directions:
- **10:30 PM: quiet-down instead of a freeze.** A turn should quiet the box down rather than stop it.
- **10:34 PM: Drayden-only triggers.** Only his own voice or messages may trigger the quiet-down. System messages are shed.
- **10:35 PM: turn it on.** Approved to run continuously on this box.

**Changed.**
- `jobs/thinking-box/thinking_box.py`: backups `*.backup-2026-11-24-2231-pre-quiet` and `*.backup-2026-11-24-2236-pre-drayden-only`.
  - **Turn modes.** The new setting is `turn_mode`, with `quiet` (the default) or `freeze`.
    - In quiet mode, turn activity puts the box in a quiet state. It keeps beating at `quiet_beats_per_minute` (default 6, clamped to 1 to 600).
    - Each light beat only advances the live-capture cursor and appends new turn text to the window, inside `quiet_beat_budget_ms` (20 ms). It checks between lines, holds its progress in memory, and writes nothing to disk. It does not re-read summaries or read call files or MANIFEST.
    - The next full beat, or a clean stop, persists that progress.
    - The process runs at `nice` 10.
    - The box returns to the full 66 BPM beat 2 s after the last trigger.
    - `freeze` restores the old full stop on a turn.
  - **Hard stop.** `run/FREEZE` is a hard stop in both modes.
  - **Triggers.** Only Drayden-originated turns trigger the quiet-down:
    - user-role relay and wrap-up lines in live-capture;
    - user-role rows from the last 2 minutes in the search index (voice relays and owner-chat messages), tracked by entry id because the index re-inserts rows with new ids;
    - `run/TURN` pings.
  - **What no longer triggers.** Iris's replies, "The call ended." notices, text with a system marker (`[`, `<`, background task, routine, subagent, tool or search output, hidden-prompt markers), unknown speakers, new call files, and summary writes. The same relay arriving in both the index and live-capture counts once.
  - **What enters the window.** Drayden's and Iris's turns are kept. System and unknown lines are shed and only counted; the counts are `ingested` in the state and `ingested_totals` in the snapshot.
- `config/thinking_box.json`: backups `*.backup-2026-11-24-2231-pre-quiet`, `*-2236-pre-drayden-only`, and `*-2241-pre-on`.
  - New keys: `turn_mode`, `quiet_beats_per_minute`, `quiet_beat_budget_ms`, and `nice`.
  - It is now `enabled: true`, `beats_per_minute: 66`, `turn_mode: quiet`, and `quiet_seconds_after_turn: 2`.
  - The `_set_off` note records the switch-on by Drayden at 10:35 PM MST.
- `tests/test_thinking_box.py`: 39 tests (backups as above). New tests cover the quiet state, its faint beats and light work, the transitions, the freeze fallback, the FREEZE hard stop, light-beat budget yielding, and user versus system classification for live lines and index rows.
- The README was rewritten for the new turn behaviour.
- A quiet-mode smoke test was added: `reviews/thinking-box-2026-11-24/smoke/smoke_quiet.py` and `smoke_quiet_result.json`.

**Smoke run (10:33 to 10:35 PM MST, scratch live file).**
- With a simulated turn line every second for 40 s, the box entered quiet in 0.25 s.
- It made 4 light beats, 0 full beats, and 0 freezes, using 0.125% of one core. Idle at the full beat, it used 0.10% of one core.
- It returned to the full beat 2.06 s after the last line.
- No beats ran while FREEZE was held. The result file counts 1 there, but that is the "beat deferred" log line.
- All 42 simulated lines were in the window, with no duplicates.

**Tests.** The official runner was used with the scaffold at 0. The total was 1,737 run, 58 fail, 5 errors, 2 skipped, against 1,725 before this change. The failing tests are identical to the 1,698 baseline.

**Turned ON at 10:41 PM MST.** `start.sh` started pid 1713491 in its own session at nice 10.
- **Backfill (24 h):** 357 live-capture turns and 1,670 call-file turns were read. In total, 927 were Drayden's, 1,100 were Iris's, and 11 system lines were shed. All 9 summary files were loaded.
- **Snapshot:** 148,346 bytes, 200 turns.
- **Steady state:** 0.43% of one core and about 27.9 MB of memory.
- It is still not wired into live calls, HOT_START, close-out, or the voice loop, and it makes no model calls. Rollback: `jobs/thinking-box/stop.sh`, or set `enabled` to false.

## 2026-11-24 10:45 PM MST: thinking box heartbeat set to 30 Hz
- Drayden (call 8d6121ae, 10:44 PM MST): beats_per_minute 66 -> 1800 (30 beats per second, 0.033 s). BPM_MAX clamp raised 600 -> 3600 in thinking_box.py (backups *.backup-*-pre-1800). Box restarted (old pid 1713491, new pid 1715371). Everything else unchanged.

## 2026-11-24, 10:52 PM to 11:05 PM MST: Thinking box relevance triage, thinking budget, and first live THOUGHT call (voice call 8d6121ae)
**Directed.** On call 8d6121ae Drayden directed four things:
- **10:49 PM: relevance triage.**
- **10:51 PM: a thinking budget**, ready but unused.
- **10:58 PM: a model hookup for THOUGHT entries.** He approved overriding the subscription-only rule for tonight's test only, with a $1.00 per day cap.
- **11:03 PM: go.** Make the first live call.

**Added.**
- `jobs/thinking-box/triage.py`: no model calls.
  - It scores the window's 200 turns and the summary sections against the newest 6 turns.
  - The score combines IDF-weighted keyword overlap (stop words removed, headers counted double), ACT-R spreading activation, a recency decay, and a call-id bonus. Spreading activation uses the pure functions imported read-only from `jobs/cognitive-arch/activation.py`; `config/cognitive_arch.json` stays OFF and is untouched.
  - It recomputes only on a dirty flag, keeps an incremental token cache, and has a 15 ms budget that aborts on a Drayden trigger. It does not run in the quiet state.
  - The snapshot gets `triage` with `relevant`, `thread_terms` and `scored_at`.
- `jobs/thinking-box/budget.py`:
  - It sets a cap of 2 calls per minute (sliding window), 10,000 tokens per hour, and $1.00 per day, with spend computed from the API's usage field at $1.25 per million input tokens and $2.50 per million output tokens.
  - A circuit breaker opens when any limit is hit or on an error, and closes after 10 minutes of quiet. An attempt while it is open restarts the quiet timer.
  - Its state is persisted atomically under a lock.
  - Knobs: `tbox.py budget [calls|tokens|dollars|breaker N | breaker reset]`.
- `jobs/thinking-box/model_client.py`:
  - It calls `https://api.x.ai/v1/chat/completions` with model grok-4.3, `reasoning_effort: none` and max_tokens 150, using the standard library.
  - The key is read only from the box process's `XAI_API_KEY` environment variable. It is never printed, logged or written, and no key file is opened.
  - It fires only when triage marks new items, and only through the budget. The prompt contains only those items, with emails and long digit runs removed.
  - The output is a THOUGHT entry (`role: thought`, `source: model`) in the window and snapshot. It is never a reply and is not wired into the voice loop.
  - Timeouts and errors trip the breaker and never crash the heartbeat.
  - Knobs: `tbox.py model on|off` and `tbox.py think-now`.
- `thinking_box.py`:
  - The config gained keys for triage, the budget and the model.
  - A trigger check now runs before each full beat when the heartbeat is faster than the 0.25 s poll.
  - The loop's wait floor went from 50 ms to 5 ms. The old floor had silently capped 1800 BPM at about 20 beats per second.
  - A light beat now always takes at least one line.
- `tests/test_thinking_box.py`: 67 tests. Four existing tests were updated for Drayden's 10:44 PM change to a 3600 BPM ceiling and for the live config being ON.

**Backups.** `*.backup-2026-11-24-2252-pre-triage-budget`, `*.backup-2026-11-24-2259-pre-model`, and `README.md.backup-2026-11-24-2301-pre-model`.

**Tests.** The official runner was used with the scaffold at 0: 1,765 run, 58 fail, 5 errors, 2 skipped. The failing tests are identical to the baseline. Before this change the count was 1,737.

**Restart and first live call.**
- **Restart (11:03 PM MST):** stop.sh, then `model on`, then start.sh. The new pid is 1725242, at 1800 BPM in quiet turn mode, and the box was started from a shell that has the key.
- **Triage:** the first triage took 11.7 ms over 219 items, with 65 matched.
- **The call (11:03:33 PM MST):**
  - It was a THOUGHT call on the 5 newly marked items: HTTP 200 in 2.36 s, 737 tokens in and 91 out, costing $0.00114875.
  - The API accepted `reasoning_effort: none`.
  - The budget recorded 828 tokens this hour and $0.001149 today, with the breaker CLOSED.
- **CPU:** about 2.0% of one core at 30 beats per second, with about 36 MB of memory.

## 2026-11-24, 11:06 PM to 11:20 PM MST: summary write stamps, age-weighted triage, and the contemplation focus (built, then stopped)
- Why: the first live THOUGHT (11:03 PM) worked from summaries written at 7:24 PM, so it described a stale state. Drayden asked at 11:06 PM for honest write times on every summary and for triage to weigh them.
- New: core/write_stamp.py. It writes "Last written: YYYY-MM-DD HH:MM:SS MST" lines in real America/Phoenix time, at the moment of writing. A line marks one of three scopes: the whole file, part of a file, or one appended block. A "Section last written:" line marks a single section.
- Writers changed (each backed up as *.backup-2026-11-24-2312-pre-stamps):
  - core/hot_tables.py build: HOT_START line 2. The stamp counts toward the 13,000 B cap; a staged build came to 12,491 B, with the same collapse as before.
  - core/hot_tables.py move-wwa: stamps the section it touched, plus a "partial" file stamp.
  - core/closeout.py step 09 (where_we_are): stamps each head section, plus a "partial" file stamp. The tail is kept byte for byte, with no stamp added.
  - core/closeout.py step 10 (present_shape): the stamp counts toward the 2,048 B cap.
  - core/closeout.py appended SUMMARIES blocks (addenda, pointer): the new block only.
  - core/closeout.py compare: now ignores stamp lines.
  - core/archive_call.py summary and jobs/freshness-gate/relay_closeout.py (summary and topup): the new block only.
  - ai-memory/build_digest.py: stamp under "# Built:".
  - core/epicenter.py: line 2; the parser ignores it.
  - jobs/continuity/memory_weight.py write_focus.
- Unchanged and not written by any script: CLOSEOUT_NOTES.md (written by hand) and standing_goals.md (Drayden's file). Existing content was not stamped or backdated. SUMMARIES.md and raw transcripts were not edited.
- core_gate.py: none of these are gated core files. `core_gate.py check` passed before and after the edits (7 hashes match).
- Triage (jobs/thinking-box/triage.py):
  - Each summary section is dated by its own stamp. Otherwise it uses the whole-file stamp. Otherwise it uses the file mtime, labeled "file mtime (no stamp)", or "section may be older" when the file carries only a partial stamp.
  - Separate decay for turns and summaries.
  - New knobs, with defaults: triage_turn_half_life_hours 6, triage_turn_age_floor 0.35, triage_summary_half_life_hours 2, triage_summary_age_floor 0.10, triage_supersede_min_terms 2, triage_supersede_factor 0.5. `tbox.py halflife [summary H|turn H]` changes them.
  - Supersede rule: a summary section older than newer turns that share 2 or more thread terms is multiplied by 0.5 and ranks below each such scored turn.
  - THOUGHT prompts now show each item's age, e.g. "(written 3.6 h ago)" or "(said 5 min ago)". Items dated by mtime are marked "by file date, may be older". The system prompt says older notes may be outdated.
- Contemplation focus:
  - 11:08 PM: Drayden asked for it. The parent stopped it at 11:10 PM: "this isn't where presence comes from." Model calls were switched off (`tbox.py model off`).
  - The code stays built but idle: `tbox.py focus "<q>" --minutes M` / `focus clear`, run/FOCUS.json, and model_client.build_contemplation_messages.
  - No focus was ever set on the live box, and no contemplation thought landed.
  - Correction: two automatic THOUGHT calls ran on the old code, at 11:08:45 and 11:10:44 PM. They used old marked items, and the second was already in flight when the model was switched off.
  - Correction: one new test called the real model client from my shell. It ran from 11:09 PM, until about 11:16 PM when the test was fixed. Tests now remove XAI_API_KEY in setUp. Details are in the report.
- Tests:
  - tests/test_thinking_box.py: 76 OK (mocks only).
  - New tests/test_write_stamp.py: 7 OK.
  - Official suite: 1,781 ran, 58 failed, 5 errors, 2 skipped. The failing set is the same as before (16 new tests).
- Box restarted at 11:18 PM (pid 1735184). It runs at 1800 BPM, model_enabled false, about 2.3% CPU.

## 2026-11-24, 11:20 PM to 11:36 PM MST: Audio input enrichment for the thinking box, built and shipped OFF (voice call 8d6121ae)

**Purpose.** Drayden directed two layers of audio input for the thinking box:
- an ambient "weather" sketch of the room, with no words, that raises a notice only when something stops being weather;
- a separation of spoken audio from ambient audio, so the two do not contaminate each other.


### Changes
1. **New `jobs/audio-enrich/`**, described in its README:
   - `pc/iris_audio_dsp.py`: the numpy signal processing (voice-activity detection, minimum-statistics noise floor, Wiener mask, YIN pitch, ambient sketch, prosody).
   - `pc/audio_features_pc.py` and `pc/requirements.txt`: the PC capture script. It is **staged on the box only**, not copied to, installed on or run on the PC.
   - `weather.py`: the baseline and notices.
   - `ingest.py`: feature lines to `state/ambient_state.json`.
   - `tb_hook.py`: the snapshot hook.
   - `synth.py`: synthetic test signals.
   - `tests/` (24 tests, all passing).
2. **`jobs/thinking-box/thinking_box.py`**: about 20 lines added. The hook is loaded by file path, and `write_snapshot()` makes one call to `merge()`. With the toggle off, `merge()` returns the triage result untouched.
   - Backup: `thinking_box.py.backup-2026-11-24-2332-pre-audio`.
   - `triage.py` was not touched.
   - The thinking-box tests still pass (76 OK).
3. **`config/thinking_box.json`**: a new top-level `audio_enrich` block, with `audio_enrich_enabled` false and `speech_enabled` false. The `thinking_box` block was unchanged (verified by diff), and `model_enabled` stays false.
   - Backup: `thinking_box.json.backup-2026-11-24-2332-pre-audio`.
   - The running box (pid 1735184) reloaded the config at 11:32:50 PM MST with no error. It was **not restarted**, so the hook is not loaded in it yet.

### Results
All test results are on synthetic signals.
- **Voice-activity detection:** accuracy was 98.7%, 98.0% and 97.8% at 20, 10 and 5 dB SNR, with a 200 ms collar at speech edges. Strict accuracy was 89 to 90%; the difference is the 190 ms hangover. Speech recall was 96 to 98%. False alarms more than 200 ms from speech were 0.4% or less. In noise only (pink, hum, a steady 1 kHz tone, white, fan steps), false alarms were 0.0%.
- **Ambient baseline during 90 s of talking:** the mean band shift was 0.2 dB with separation, against 15 to 23 dB for a naive all-frames sketch. The worst single second moved 1.6 dB, against 22 to 32 dB naive. The weather baseline drifted 0.5 dB, and no notices fired.
- **Weather:** a 12 dB step gave a notice 2 s after onset and was absorbed as the new normal after 272 s. A 2 s blip gave no sustained notice. A quieter step gave a "quieter" notice that ended when the room came back. A clatter gave a transient notice.
- **Pitch:** the median error was 0.36%, with 100% of frames within 5%. The speaking-rate proxy ranked a faster speaker above a slower one (2.9 vs 4.9 peaks per second for 3 vs 6 syllables per second).
- **CPU:** about 9 ms per second of audio with the speech layer off, and 11 ms with it on (about 1% of one core).
- **Real-audio sanity check (read only):** three 5-minute stretches of Drayden's own mic tracks in `ai-memory/audio-copy`, decoded through a pipe, with no file written and no prosody extracted. Results: 23 to 71% of frames were voice, and the 90th-percentile ambient level dropped 4 to 9 dB once voice was taken out.
- **Official suite** (`reviews/audio-enrich-2026-11-24/`): 58 failures and 5 errors, the same as the baseline. No new failures.

### Not done, waiting for Drayden
- Copying, installing or running the PC script.
- Turning on `audio_enrich_enabled` or `speech_enabled`. Guest's consent is needed for the speech layer.
- Restarting the box to load the hook.
- A copy schedule from the PC to the box.

## 2026-11-24, 11:41 PM to 11:59 PM MST: Audio enrichment turned on, "Guest's here" switch, measurement sync and compressed-audio door (voice call 8d6121ae)

**Approvals.** Drayden, on the call:
- 11:40 PM: the "Guest's here" switch, turning the box toggles on, the box restart, the PC copy and the probe and selftest.
- 11:42 PM: measurement sync every 30 s.
- 11:46 PM: rule change. Compressed Opus audio, about 16 kbps, may cross from the PC to the box. Raw audio still never does.

### Changes
1. **"Guest's here" switch.** It's a plain flag, with no voiceprint and no speaker ID.
   - On the box: `ingest.py guest on|off|status` sets `audio_enrich.guest_here`.
   - On the PC: a `GUEST_HERE` flag file, set and cleared by `guest_on.bat` and `guest_off.bat`, checked about once a second.
   - While it's on, the speech layer and the audio stream pause on both sides, and the ambient measurements continue.
2. **Box config** (backups `thinking_box.json.backup-2026-11-24-2341-pre-guest`, `-pre-sync` and `-pre-stream`):
   - `audio_enrich_enabled` and `speech_enabled` are now true.
   - New keys: `guest_here` false, `sync_enabled` false, `poll_seconds` 30, `audio_stream_enabled` false, `audio_ring_seconds` 30.
   - `model_enabled` is still false.
3. **Thinking box restarted** at 11:42:44 PM MST as pid 1749880, from a shell that has XAI_API_KEY. Its environment does contain the key; I checked the name only and never printed the value.
   - Model calls are off, and the snapshot hook is loaded.
   - `ingest.py run` started as pid 1750043.
   - The hook's new `audio` section only loads at the box's next restart.
4. **New files** (described in the README update):
   - Box side: `features_poller.py`, `audio_receiver.py`, and `jobs/audio-enrich/.venv` (system site packages plus websockets 17.4).
   - PC side: `pc/doors.py`, `pc/audio_stream.py`, `pc/af_common.py`, `pc/features_server.py`, `pc/start_features.bat`, `pc/stop_features.bat`, `pc/guest_on.bat`, `pc/guest_off.bat`.
   - Tests: `tests/test_features_sync.py`, `tests/test_audio_stream.py`.
   - The features token (`secrets/features_token.txt`) is new and is not the audio pipe's token.
   - Backups are in `jobs/audio-enrich/backups/`.
5. **PC.**
   - Created `C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\` and copied the files and the token there. The sha256 hashes match.
   - Created that folder's own `.venv` (numpy 2.5.5, sounddevice 0.5.6, av 19.0.2, websockets 17.4). The call-capture venv was only used read-only, for the import check.
   - Ran `--probe` and `--selftest` only. **No live mic capture, server or tunnel was started.**
   - Capture (pids 8632 and 2700), the audio-pipe sender (13300), the launcher (14232) and its cloudflared (12040) were not touched and are still running.

### Results
- **audio-enrich tests:** 39 pass with the venv Python. With the system Python, 39 run and the 4 stream tests are skipped.
- **Thinking-box tests:** 76 pass.
- **Official suite** (`reviews/audio-enrich-2026-11-24/run_suites2.out`): 58 failures and 5 errors, the same as the baseline.
- **Stream over localhost**, synthetic speech:
  - latency from the end of a packet's audio to decoded on the box: 1.7 ms median and 2.0 ms at the 95th percentile on the box; 2.7 ms and 4.0 ms on the PC loopback
  - 65 to 69 bytes per 30 Hz beat, including the 8-byte header
  - encoding cost 21 ms of CPU per second of audio on the box and 42 to 47 ms on the PC; decoding plus the signal processing cost 31 ms on the box
  - zero packets were sent while "Guest's here" was on
- **No tunnel test was run.** The real tunnel's latency is not measured yet.

### Waiting for Drayden, after hangup
The exact steps are in the README and in the report: start the PC side, switch on `sync_enabled` and `audio_stream_enabled`, start the poller and the receiver, and restart the box.

## 2026-11-24, 11:44 PM to 11:59 PM MST: Local word-level ASR installed in its own PC folder (voice call 8d6121ae)

**Approval.** Drayden approved, spoken on voice call 8d6121ae at 11:44 PM MST, installing a local speech recognizer on his Windows PC with word-level timestamps, for the perception system's per-word acoustic slices. It had to be local, with no cloud and no metered APIs, and light enough to run alongside capture. The live microphone was left off.

**Choice.** `faster-whisper` 1.2.1 with CTranslate2 `int8` on CPU, English `base.en`, `word_timestamps=True`. The capture stack already uses this exact model and compute type. The 148 MB snapshot is already on disk at `C:\Users\<PC_USER>\IrisCall-Windows\models\models--Systran--faster-whisper-base.en\snapshots\3d3d5dee26484f91867d81cb899cfcf72b96be6c`, so nothing large was downloaded. `tiny.en` was not chosen because it is not cached (it would have needed a download during the live call) and its word boundaries are a bit worse. `sherpa-onnx` was left as a later option for streaming; it would have needed a new model. The PC is an AMD A8-9600 (4 cores at 3.1 GHz, Radeon R9 M360, no CUDA, 16 GB RAM with about 7.7 GB free, 864 GB free on C:). The wrapper defaults to 2 CPU threads and below-normal priority so capture can keep the other cores.

### What was installed
- New folder only: `C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr\`, with its own `.venv` (Python 3.13.17). About 280 MB.
- Packages: `faster-whisper` 1.2.1, `ctranslate2` 4.9.0, `av` 19.0.2, `onnxruntime` 1.31.1, `tokenizers` 0.23.3, `huggingface_hub` 2.4.0, `numpy` 2.5.5, `psutil` 7.2.2.
- Scripts (mirrored to the box at `jobs/audio-enrich/pc/word-asr/`, without the model or the venv): `word_asr.py` (file in, JSON words out, plus a chunked mode), `run_offline_test.py`, `requirements.txt`, `README.md`.
- The live capture process, its files, its venv, `audio-pipe`, and `audio-features` were not touched. Capture pids 2700 and 11240 were still running after the test, unchanged. No microphone was opened. No model cache was created under `word-asr` or the user Hugging Face hub.

### Offline test (11:55 PM to 11:58 PM MST)
Completed recording only: `C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus`, a 50-second window starting 20 minutes in. The live call stem `call-2026-11-24-30` was refused. Raw audio did not leave the PC. The compact report is `jobs/audio-enrich/pc/word-asr/test-results/summary.json`.

**File mode (the whole 50 s window).** Word timestamps work.
- 113 words in 12.2 s wall time. Real-time factor **0.243**.
- Peak RAM 166 MB. Process CPU 153%, which is 38% of all 4 cores, with 2 threads. Model load took 11.2 s.
- Timestamps were monotonic, with no overlaps and all 113 words inside the window.
- Sentence-final pauses of 0.5 to 1.7 seconds lined up with the punctuation (after "package?", "item?", "built.").
- First 15 words, start–end in seconds: update 0.00–0.44, so 0.44–0.78, can 0.78–1.08, we 1.08–1.28, can 1.28–2.08, we 2.08–2.26, design 2.26–2.62, it 2.62–2.94, or 2.94–3.10, do 3.10–3.24, it 3.24–3.40, can 3.40–3.62, you 3.62–3.80, do 3.80–3.94, as 3.94–4.08.
- Known limitation: a few low-confidence words smear. One "concrete" was stretched over 3.5 s at probability 0.08, and a neighboring "a" had zero duration. High-confidence words look tight.

**Chunked mode (2.0 s windows, no overlap), lag estimate.**
- 25 chunks. Median wall **3.2 s** per chunk, mean 4.0 s, 95th percentile 9.8 s, max 11.2 s. Mean real-time factor 1.98. Peak RAM 164 MB.
- This does not reliably meet the 1–2 second lag target on this CPU. Short Whisper windows have a high per-call overhead. A streaming `sherpa-onnx` transducer is the follow-up if tighter lag is required. Batch/file mode is already well under real time, so alignment after a short buffer is fine for tonight's tests.
- Live recognition was not started.

### Risks of running it alongside capture
The live capture process already has `base.en` loaded in its own venv. A second process will add about 166 MB of RAM and, while transcribing, about 38% of the machine's CPU at 2 threads. Default below-normal priority and 2-thread cap are there so capture and the live call keep the other cores. If both run heavy work at once, the real-time factor will get worse and capture transcription could slow. Do not point this at the live call recording, and do not start a live-mic loop from this folder while a call is being captured.

## 2026-11-25, 12:31 AM to 12:39 AM MST: Nemotron streaming recognizer moved to the box and connected live (voice call cab8967e)

**Approval.** Drayden first authorized mid-call live use at 12:23 AM MST, then at 12:31 AM MST directed that the Nemotron streaming recognizer run on Iris's computer, not on his PC. PCM fan-out is 127.0.0.1:18795. Port 8790 is box egress infrastructure and was not used.

### PC unpack stopped
- Killed only the model-unpack pids 7272 and 9584 on the PC. The `word-asr-stream` folder and the downloaded tarball were left in place; nothing was deleted. Capture (pid 4192) and turn_watcher (pid 15112) were not touched. audio-pipe and audio-features were not touched.

### What was installed on the box
- New folder `/workspace/iris/jobs/audio-enrich/word-asr-stream-box/` with its own `.venv` (Python 3.13.5): `sherpa-onnx` 2.0.1, `numpy` 2.5.5, `av` 19.0.2, `psutil` 7.2.2.
- Model: `sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11` under `models/` (not dist/build/out/target/.cache). Official tarball SHA256 `c6bf5e0df765f9d5b43bc9e0536d4b4b3e7d40bdf5ecf13e45f134c51c05ae3a` (475,271,763 bytes). Extracted encoder 657,601,403 bytes, decoder 14,978,075, joiner 9,504,438, tokens.txt 131,440.
- Scripts: `stream_box.py`, `requirements.txt`, `README.md`. Test audio (the finished `call-2026-11-24-29-you.opus`) is in `test-audio/`.

### Offline timing test (partial)
A 50-second real-time test on that finished recording was started at about 12:37 AM MST (2 threads, nice +10). The model loaded in 2.63 s at 949.5 MB RSS, and the 50 s window decoded in 0.38 s. The run was interrupted at 12:37 while it was feeding 100 ms chunks at real-time pace, before lag and RTF were written. No complete file-test lag numbers exist from that run.

### Live, started 12:38 AM MST
- Process pid **1781369**, connected to **127.0.0.1:18795** on the first attempt. It is not connected to 8790.
- Words are being written to `/dev/shm/iris-audio/words.jsonl` (tmpfs, last ~5 minutes). Raw audio from the live feed is not written to disk.
- After about the first half-minute, 33 finalized words had per-word emission lag median **0.463 s**, p95 **0.676 s**, max **0.756 s** (100% ≤ 1 s, well under the 1–2 s target). Peak RSS about **987 MB**. Two threads, nice +10.
- Sample finals (word times are PC capture epoch, shown in MST / America/Phoenix):
  - 12:38:49 AM: "Watching for the recognizer to pick up" (e.g. Watching 12:38:47.04–12:38:47.20, lag 0.65 s).
  - 12:38:57 AM: "Are we gonna have to hang out the call, or is this something that you can switch on live" (e.g. gonna 12:38:53.73–12:38:53.81, lag 0.08 s; have lag 0.76 s).
  - 12:39:00 AM: "Checking if it's live switchable".
  - 12:39:02 AM: "Back yet".
- The fan-out socket closed at 12:40:07 AM MST (the receiver process was replaced). The client was restarted at 12:41:28 AM MST as pid **1783214**, again on 127.0.0.1:18795, and auto-reconnect was added so a later drop will not kill it. Words resumed immediately (e.g. 12:41:39 AM: "Kind of a wall unit thing that's kind of noisy it's cold outside so it's been cycling on and off regularly"; 12:41:41 AM: "It's on right now").
- The thinking box can read `/dev/shm/iris-audio/words.jsonl`. The recognizer was left running (pid 1783214).

## 2026-11-25 12:23–12:45 AM MST — audio activation during call cab8967e, then RAW mode (Drayden's 12:31 AM override)
- Activated: config backup, sync_enabled/audio_stream_enabled true; thinking box restarted with the key in env (model_enabled false).
- PC quick tunnel hit trycloudflare HTTP 429; added tunnel-keeper retry (60→600 s backoff); tunnel came up 12:31:33 AM.
- 12:31 AM override: PC now RAW send-only (`audio_features_pc.py --raw --tunnel`): int16 16 kHz mono PCM over the token door, no measurements/speech layer/measurement door on the PC. Tunnel adopted across restarts (tunnel_adopt.json; KEEP_TUNNEL marker).
- Box `audio_receiver.py`: decodes raw PCM, runs the full DSP on the box, writes numbers-only lines to incoming/features-box-*.jsonl (ingest reads them), 30 s RAM ring, beats.json, PCM fan-out on 127.0.0.1:18795 (<f64 cap_t><u32 n><int16…>; lagging clients dropped; nothing while Guest's here). 8790 not used (box infrastructure).
- Poller stopped, sync_enabled false. Clock: live tping/tpong offset over the WebSocket (PC doors echo), fallback audio_clock_correction_ms=-255.
- Backups: backups/*-pre-raw, *-pre-clock (box and PC), config/thinking_box.json.backup-*-pre-activate/-pre-raw/-pre-clock. Tests: tests/test_raw_stream.py PASS; audio_stream 4/4, features_sync 8/8, audio_enrich 27/27.

## 2026-11-25, 1:22 AM to 1:29 AM MST: Post-call contemplation through the thinking box's beat loop (voice call cab8967e)

**Purpose.** Drayden approved, on live call cab8967e at about 1:22 AM MST, giving the post-call contemplation a pulse: instead of the journal entry landing as one flat text write, it runs through the thinking box's beat loop at 60 Hz. Content and depth stay exactly the same; only the execution mechanism changed. No contemplation was run, and nothing live was restarted (the call was in progress).

**What it was before.** The contemplation is the `=== JOURNAL ===` section Iris writes in the close-out notes. `core/closeout.py` step 12 filled the placeholders and appended it verbatim to `ai-memory/contemplation/journal.md` (append-only, prefix-checked). The thinking box's separate "contemplation focus" (run/FOCUS.json, model THOUGHT calls) was not part of the close-out and is unchanged; model calls stay off.

### Changes

1. **New `jobs/thinking-box/contemplation_walk.py`** (standard library only). It splits text into sentence/line units whose join is byte-identical, writes a request to `jobs/thinking-box/handoff/contemplation/`, checks box readiness, and provides the box-side `Walker` (one unit per beat, per-beat trace, result file with sha256).
2. **`jobs/thinking-box/thinking_box.py`.** Picks up requests on full beats when `contemplation_via_beat_loop` is true. It walks one unit per beat (`contemplation_beats_per_unit`, default 1) at `contemplation_beats_per_minute` (default 3600, which is 60 Hz) while a walk is active, then returns to the configured rate. Each unit is recorded beside a perception brief: box mode, the top 3 triage items, and the ambient and audio summary, refreshed about once a second. The walk pauses while Drayden's turns quiet the box. The per-beat trace goes to `ai-memory/contemplation/beats/<call8>-<time>.beats.jsonl`. The box writes `run/capabilities.json` at start. The box never writes the journal. **This box code needs a box restart to load.** The running box (pid 1796852) was not restarted.
3. **`core/closeout.py` step 12 (`do_journal`).** It fills the JOURNAL text exactly as before. When the toggle is on and the running box has announced the capability, it hands the text to the box and waits (timeout `contemplation_walk_timeout_seconds` (30) + 3x the expected walk). It checks that the walked text is byte-identical (sha256) and appends it through the same append-only path. In every other case, it appends the same text directly and adds a warning (not a gap) that says why: toggle off, box down or old code, shadow run, timeout, mismatch, or error. The step's result line says which route was taken, and the run's state.json keeps the walk summary.
4. **`config/thinking_box.json`.** Added `contemplation_via_beat_loop: true`, `contemplation_beats_per_minute: 3600`, `contemplation_beats_per_unit: 1` and `contemplation_walk_timeout_seconds: 30`, plus a `_contemplation_beat_loop` note. The running box hot-reloaded the file without incident; its old code ignores the new keys.
5. **Tests.** `tests/test_thinking_box.py` gained `TestContemplationBeatLoop` (7 tests, including a real box process walking at 60 Hz against a 1 Hz base rate). `tests/test_closeout_driver.py` gained `ContemplationBeatLoopTests` (4 tests: walked route identical, no capability falls back, toggle off is the old write, a silent box times out to the direct write). Results: thinking box 83/83 OK, close-out driver 23/23 OK. `closeout.py deps` ok, and `core_gate.py check` PASS (no core files touched).

**Backups.** `*.backup-2026-11-25-0124-pre-contemplation-beat` beside each edited file (thinking_box.py, config/thinking_box.json, core/closeout.py, both test files, CHANGELOG.md, both READMEs).

**Rollback.** Set `contemplation_via_beat_loop` false (hot-reloaded; close-out goes back to the old direct write at once), or restore the backups.

**Takes effect.** The close-out side is live now. The box side starts working at the next thinking-box restart (`jobs/thinking-box/stop.sh` then `start.sh`, after the call). Until then, close-outs write the journal directly, exactly as before, with a "box restart needed" warning.


## 2026-11-25, 11:10 PM to 11:25 PM MST: Solo contemplation window (Drayden, end of voice call f73d47a4, ~11:07 PM MST)

**Purpose.** "Feel free to build it and run it." A background, model-free contemplation window in the thinking box, so I can exist and notice without a call, without language-thinking and without API cost.

- New: `jobs/thinking-box/solo_window.py`; hooked into `thinking_box.py` on full beats; `tbox.py solo on|off|status|now [S]`; `core/closeout.py solo-notices` (and `template` prints the notices to stderr; stdout skeleton unchanged); tests `tests/test_solo_window.py` (19) plus `solo_window.py` added to the no-network import check.
- Config (`config/thinking_box.json`, hot-reloaded): `solo_window_enabled` plus `solo_*` schedule and bound keys; see `_solo_window` there and the README section. model_enabled stays false.
- Output: `ai-memory/contemplation/solo/YYYY-MM-DD.jsonl` (mechanical notice records + one summary per session) and `solo/latest.json`.
- Backups: `*.backup-2026-11-25-2312-pre-solo` beside every edited file. Box restarted once (pid 1840661 -> 1928779) to load the code; audio receiver untouched.
- Rollback: `tbox.py solo off` (solo_window_enabled false).

## 2026-11-27 (late evening MST): Voice ownership framework, Phase A (call 488d4e67)
Built `/workspace/iris/jobs/voice-ownership/` on the box only: transport adapter (Mock working; GrokBotWindow and XaiApi stubs), context packager, rule-based triage, voice-layer spec and TTS interface (no synthesis), offline interrupt decision logic, README and PHASE_B_PLAN. New config `/workspace/iris/config/voice_ownership.json` (transport "mock", no secrets). Tests: 26 of 26 passed on fixtures. Nothing on the PC, the live audio jobs, the supervisor or call capture was touched.

## 2026-11-27 (late evening MST): Briefing-packet levers and thinning experiments (call 36357d6c)
Added `jobs/voice-ownership/context_packager/levers.py` (named levers, config block `packet_levers` in config/voice_ownership.json, baseline about 10,000 tokens with nothing cut), `experiments_run.py`, and 15 experiment runs under `jobs/voice-ownership/experiments/` (packets, logs, EXPERIMENT_REPORT.md). Read-only on memory files; no model calls; nothing on the PC. Tests: 37 of 37 passed (11 new lever tests).

## 2026-11-27 11:09 PM MST: Briefing-packet total cap raised to 8,000 (call 36357d6c)
At Drayden's request, on the box only. Backup: `config/voice_ownership.json.backup-2026-11-27-2305-pre-cap-8000`. `packet_levers.total_cap_tokens` set from null (no total cap; baseline ~10,094 tokens, nothing cut) to 8,000. The old packager default in `jobs/voice-ownership/context_packager/__init__.py` (`build()` `token_budget`) was raised from 3,000 to 8,000. `packager.token_budget` in the config was already 11,000 (set when the levers block was added so the old path would not cut at the ~10,000 baseline) and was left unchanged. Test `test_baseline_from_config_valid_and_untruncated_on_real_sizes` now expects 8,000. No model calls; nothing on the PC.

## 2026-11-27 11:12 PM MST: where_we_are.md mid-call refresh (call 36357d6c)


## 2026-12-01, 3:17 PM MST: Mic ASR upgrade, Parakeet second pass + longer endpoint (Drayden approved background work, make live ASAP)
- **Was:** mic ASR = sherpa-onnx Nemotron 3.5 streaming 0.6B int8 (560 ms), endpoint after 0.4 s trailing silence, which cut phrases mid-thought and garbled them. Today's call audio was not saved (raw audio never touches disk by design), so tested on a 3 x 100 s slice of the Nov 24-29 call recording (`word-asr-stream-box/test-audio`).
- **Now (mic channel only, `words.jsonl`):** Nemotron still gives partials; endpoint rule2 raised 0.4 -> 0.8 s; at each non-empty final the utterance audio (RAM only) is re-decoded by Parakeet-TDT 0.6B v2 int8 (offline, sherpa-onnx, 3 threads) and the final's `text` is replaced. Record keeps `text_stream` (original), `asr2`, `asr2_s`, `audio_s`. Falls back to the streaming text on any error or odd length ratio. Speaker channel (`words_iris.jsonl`) untouched; consumers need no change (they read `text`; `words` timestamps still come from the stream pass).
- **Measured:** Parakeet real-time factor 0.066 (84 s audio decoded in 5.6 s; slowest single utterance 1.25 s). Streaming Nemotron RTF about 0.25 at 4 threads. Whisper small/medium/large-v3 were tried as second pass and rejected (medium.en RTF about 1.1, not real-time safe; all three hallucinated loops on this quiet mic audio).
- **Files:** `jobs/audio-enrich/word-asr-stream-box/stream_box.py` (backup `stream_box.py.backup-20261201-1458-asr-upgrade`), new `config/asr_second_pass.json`, model in `/workspace/asr-upgrade/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8` (other downloaded models and the test scripts are in `/workspace/asr-upgrade`, deletable). Mic ASR process restarted once (pid 813514 -> 990008) by SIGTERM; the audio supervisor respawned it. Nothing on the PC; voice loop not started.
- **Revert:** set `"enabled": false` in `config/asr_second_pass.json` (hot-reloaded at the next final: Parakeet text off; the 0.8 s endpoint needs a mic-ASR restart to return to 0.4). Full revert: restore the stream_box.py backup, then `kill -TERM` the `--fan-port 18800` stream_box process (supervisor respawns it).
- **Not done / option:** PC-side word timestamps (needs Drayden's OK). The mic is quiet (active speech RMS about 0.01; 8-17x gain needed); AGC is coded (`gain_normalize`) but off because it did not help the streaming model in the test.

## 2026-12-01 3:27 PM MST echo guard threshold
- Echo "I'm here, Drake. I can't marry you." (my "I'm here, Drayden. I can hear you." misheard by the Parakeet second pass) matched 0.57 inside the playback window and passed as his turn. context_packager/echo_guard.py: inside a playback window and >=4 words, need 0.5 (was 0.6). Backup echo_guard.py.backup-20261201-1526-echo-threshold. Shadow watcher restarted.

## 2026-12-01 ~3:47 PM MST: Voice loop — single raw conversation log; box-side triage; no reply-file instruction (Drayden t3445 / 3:43–3:47 PM)

**1. Single raw log** (`single_raw_log_enabled`, default true). The packet's conversation context is one chronological back-and-forth: Drayden = mic ASR, Iris = the text actually played through the speakers (`played_replies.jsonl`, else `voice_loop.log` playback windows; speaker-channel ASR is fallback only and stays for echo filtering). Epicenter is kept, rebuilt as a condensed view of that same log (not reply-file / processed reply text). `his turn` unchanged. package_gate no longer drops his lines from live_tail/recent_raw when the flag is on.

**2. No reply-file protocol on the packet** (`reply_instruction_enabled`, default false). Packets are not appended with the draft-decide / reply-inbox / "chat must match spoken text" instruction (including the voice_loop fallback). Grok Bot just answers in the chat.

**3. Box reads the chat and decides** (`reply_source`, default `window`). voice_loop waits on `grokbot_window.read_new`, then `sorter.ingest` (answer/update/file) and `conscious_pass.review` (pass/edit/rewrite) on the box, logs `logs/shadow_pipeline/reply_decisions.jsonl` (`source: box`), and speaks the output. Revert of 2+3: `reply_instruction_enabled` true and `reply_source` `inbox`.

**Files.** `context_packager/live_context.py`, `package_gate.py`, `shadow_pipeline/shadow_watcher.py`, `launcher/voice_loop.py`, `launcher/config.json`, `triage/draft_decide.py` (new `record_box`). Backups: `*.backup-20261201-1545-single-log`. Shadow watcher restarted. LOOP_STOP left in place (voice_loop reloads on the next call). Nothing on the PC.

**Revert.** `single_raw_log_enabled` false; `reply_instruction_enabled` true; `reply_source` `inbox` (hot-read; restart the shadow watcher for change 1). Or restore the backups and restart the watcher.
