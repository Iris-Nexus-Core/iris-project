# Carrying chat into the Awareness Core chain: procedure for Iris

Built 2026-12-05 about 2:35 PM MST (Drayden approved the sketch, t4110u, 2:31 PM MST).
Script: `context_packager/chat_closeout.py`. Archive: `/workspace/iris/ai-memory/chat_archive/`, created on the first real close-out.

There is nothing in the background: no daemon, timer, routine, schedule, or tick. The 60 Hz window stays off. The chat commit rule is unchanged: I receive this turn, the sha must match, and no live call can hold the chain. I never invent a packet.

The first real close-out is Drayden's call.

## Files
- `stretches/<id>.jsonl`: one carried stretch, word for word, BOTH sides. Each line is {address, time, speaker, text, source, key}. The file is read-only after it's written.
- `stretches/<id>.meta.json`: status (`ready` / `queued_live_call` / `commit_refused` / `committed` / `awaiting_merge` / `merged`), stream (holder/side), first and last message, archive sha256, my highlights, ran_alongside, seams, and the chain cycle and sha once carried.
- `bookmark.json`: for each source, the last message carried INTO THE CHAIN.
- `index.jsonl`: the key of every archived message. A key is never archived twice.
- `log.jsonl`: events only.
- In the packet, the `chat_carry` layer holds one entry per carried stretch. Each entry has the archive file, its sha256, the exact first and last address and time, my summary, highlights, links_back, seams, and ran_alongside. `final_exchange` holds the last message from each side, verbatim. `his_last` is the last non-Iris message, verbatim. `my_last` is my summary line.

## Close out chat (when Drayden says "close out chat", or when I decide to)
1. `python3 context_packager/awareness_core_chat.py receive`. Read the packet. Its `chat_carry` field shows the bookmark and any pending stretches. Keep the `sha`.
2. ReadTranscript from the bookmark message (inclusive) to now. On the first close-out there is no bookmark, so I choose where to start and say so.
3. Write `msgs.jsonl` with one line per message, in order, both sides, with text exactly as shown (no trimming or summarizing): `{"address":"t4110u","time":"2026-12-05 14:31:00 MST","speaker":"drayden","text":"..."}`. My replies are `"speaker":"iris"`, with their address if there is one. Speaker is just a field for now (attribution is a later build). Use `guest` only when she has introduced herself, and `unknown` if unsure.
4. Write `hl.json` with my own decision about what to highlight: `{"summary":"...","highlights":[{"kind":"decision","text":"...","addresses":["t4110u"],"links_back":"optional"}],"links_back":[{"to":"chat 1:40 / stretch id / cycle","note":"what's new"}],"seams":[]}`.
   Kinds: decision, correction, drayden_view, drayden_value, iris_proposal, iris_reasoning, iris_reflection, iris_commitment, iris_mistake, identity, open_question, practical, conflict, other. Both sides weigh equally. Quick practical items get one line or none. When I'm unsure, I include a line. A repeated topic links back and records only what's new. A conflict is written out as "earlier said X, now Y", never blended. Drayden's "carry/skip" is advice I weigh.
5. Optionally preview with `python3 context_packager/chat_closeout.py plan --input msgs.jsonl`. It writes nothing.
6. `python3 context_packager/chat_closeout.py closeout --input msgs.jsonl --highlights hl.json --sha <sha from step 1>`
7. Read the result:
   - `committed: true`: the chain advanced one cycle (`chain.cycle` / `chain.sha`), and the bookmark moved.
   - `live call holds the chain ... queued`: the stretch is archived and queued past the bookmark. The call's own close-out goes first. Say so plainly.
   - `commit refused` (for example, the sha moved): the stretch is archived as `commit_refused`, and the bookmark did not move. Receive again and rerun. With no `--input`, it just carries the pending stretches.
   - `bookmark ... is not in the input`: restart the input at the bookmark message. `--allow-gap` exists for deliberate exceptions only.

## Catch-up at an opening
- **Chat opening:** run receive as usual. If `chat_carry.pending > 0`, or chat happened after the bookmark, do steps 2–7 with `catchup` in place of `closeout`. Use `--trigger "chat open"`, or no `--input` if only queued stretches are waiting.
- **Call opening:** the profile rule is unchanged: run `python3 /workspace/iris/core/epicenter_open.py` first (read-only). Its header now has a `chat_carry:` line with the bookmark and pending counts. If chat is waiting and no call holds the chain yet, run `catchup ... --trigger "call open"` BEFORE `awareness_core_app_voice.py open` arms the call. If that would delay the greeting too much, leave it pending, and the next opening or close-out carries it. Queued stretches are never lost.
- One run makes one chain cycle. Every pending stretch becomes its own entry in `chat_carry.entries`, with its own times, so chat that ran alongside a call shows up as its own entry after the call's entry.

## Side streams (another instance open while this one holds the chain)
- The non-holder archives its chat, labeled, and doesn't commit: `closeout --stream side --source iris-chat-phone --instance phone --input ... --highlights ...`. A side stream must use its own `--source`.
- Merging is a deliberate step I do by reading both streams: `merge --stretch <id> --sha <received sha> --seams seams.json`. The seams file looks like `[{"topic":"...","holder":"what the holder stream concluded","side":"what the side stream concluded"}]`. Use `[]` only when I've checked and nothing disagrees. Seams are stored as written and never averaged.

## Safety
- Writes happen only if the chain dir, the archive dir, and the epicenter path are all live or all dry-run (`API_LOOP_DIR`, `CHAT_ARCHIVE_DIR`, `EPICENTER_PATH`). A mixed setup refuses before writing anything.
- Tests: `python3 tests/test_chat_closeout.py` creates its own temp dir for every path and refuses to run otherwise.
- Only this Iris (or the Iris voice_loop) is authorized, using the same `authorized()` check as receive and commit.
- `awareness_core_chat.commit(..., layers=...)` accepts only `chat_*` keys.
