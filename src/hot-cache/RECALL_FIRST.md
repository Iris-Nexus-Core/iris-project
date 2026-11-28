# RECALL FIRST: the hot cache (Iris, read this when asked "what did we say about X")

**Rule.** For anything Drayden (or anyone) *said*, search the full transcripts here FIRST, before summaries, the day log, or the index.
Summaries and HOT_START are clipped views; this cache holds the whole call, verbatim, word for word.
(Why: 2026-11-28 2:15 PM MST I missed the 11:44 AM "go with my intuition" quote because I searched summaries and the day log, not the full call transcript.)

Never iCloud. Do not edit any file in it by hand: it is append-only.

**One-line search (exact, every word must be on the line, case-insensitive; newest call first):**
`/workspace/iris/hot_cache/hc find "go with my intuition"`   (multiple words: `hc find intuition qwen`; add `-C 2` for neighbouring lines, `--call 8f602fd3` to limit to a call)
**Natural-language / fuzzy (ranked by how many rare words match):** `/workspace/iris/hot_cache/hc recall intuition qwen after-processor`
**Read the surrounding turns:** `/workspace/iris/hot_cache/hc show 8f602fd3 -g "go with my intuition" -C 4`   (or whole call: `hc show 8f602fd3`)
**Fastest raw form (5 ms):** `rg -i -F "phrase" /workspace/iris/hot_cache/segments`
`memory_search.py find ...` now prints the hot-cache hits first, then the old summary/index hits.
Output line: `<id> <kind> <date> <segment>:<line> | <text>`. Relay/app lines start with the exact MST timestamp.

**What is in it.** relay dumps (kind `relay`), PC whisper logs (`raw-final`, `raw-variant`), app call records for calls with no relay dump
(`app-render`, rendered in relay format), epicenter closed copies (`epicenter-closed`), anything added with `hc append`.
Same call can appear as more than one kind (app record and PC log word things differently). Search both; `--kind relay` narrows.

**Pointer format** (`pointers.jsonl`, one JSON line per record, written after its bytes are safely on disk):
`{"v":1,"id":"8f602fd3","kind":"relay","start":"2026-11-28 10:54:54 AM MST","end":"2026-11-28 11:51:21 AM MST","seg":"seg-0002.log","off":544192,"len":50673,"sha256":"...","src":"ai-memory/transcripts/relay/8f602fd3.relay.txt","appended":"2026-11-28T14:30:01-07:00"}`
`off`/`len` = byte offset and length of the raw text inside `segments/<seg>` (each record is preceded by one `#### HC id=... ####` header line).
Read it directly: `python3 -c "f=open('segments/seg-0002.log','rb');f.seek(544192);print(f.read(50673).decode())"`.
Every SUMMARIES.md block closed after 2026-11-28 carries `- Cache: hot_cache seg-NNNN.log@off+len id=... kind=...` beside its `- Source:` line (older blocks: look the id up with `hc show <id>` or `grep <id> hot_cache/pointers.jsonl`).

**Keeping it current.** Automatic: the close-out summary step (`relay_closeout.py summary|topup`, `archive_call.py summary`) appends the call and writes the Cache line;
`archive_call.py sync` runs `hc sync` (catch-up: appends anything missing, idempotent). Manual: `hc sync` (add `--all` to include a call that ended under 15 min ago), `hc status`, `hc verify`.
A call that is live right now is not in the cache until it closes; for the live call use the epicenter / relay text.
Cache size/shape: ~900 KB segments (so each uploads to OneDrive), closed segments are read-only, only the newest segment and pointers.jsonl grow.
