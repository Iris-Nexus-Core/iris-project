# RECALL FIRST: the hot cache (Iris, read this when asked "what did we say about X")

**Rule.** For anything Drayden (or anyone) *said*, search the full transcripts here FIRST, before summaries, the day log, or the index.
Summaries and HOT_START are clipped views; this cache holds the whole call, verbatim, word for word.
(Why: 2026-11-28 2:15 PM MST I missed the 11:44 AM "go with my intuition" quote because I searched summaries and the day log, not the full call transcript.)

Never iCloud. Do not edit any file in it by hand: it is append-only.

**Conversation search uses two passes** (default, 2026-11-28, call f509a432). Pass 1 is a neutral OR of the topic terms, with loaded/evaluative words (trust, autonomy, landed, decided, agreed, …) stripped. Pass 2 builds a tighter AND/phrase query from distinctive words that actually appeared in the pass-1 hits (frequency vs. the rest of the cache). Both queries are printed so the reasoning is visible. If pass 2 has no hit, pass 1 is the fallback. For a multi-word query whose terms never share a line, that fallback ranks hits by how many topic terms appear in the line plus nearby lines in the same record (±3 lines or 2 minutes). When terms already share a line, or the query is a single word, ranking is unchanged. Toggle: `split_vocab_fallback` in `two_pass.json` (or `HOT_CACHE_SPLIT_VOCAB=0`).
`/workspace/iris/hot_cache/hc find2 12-pick cap`   or   `hc find 12-pick cap`  (two-pass is the default for `find`)
Loaded-word example: `hc find2 trust autonomy 12-pick cap decided` — pass 1 searches `12-pick | cap`.
**Exact AND (old one-pass, every word on the line, case-insensitive):** `hc find --one-pass "go with my intuition"`  (or `HOT_CACHE_TWO_PASS=0`; toggle file: `hot_cache/two_pass.json`, `"enabled": false` reverts `find` and the memory_search transcript prelude).
Add `-C 2` for neighbouring lines, `--call 8f602fd3` to limit to a call, `-n 20` to cap hits.
**Natural-language / fuzzy (ranked by how many rare words match):** `/workspace/iris/hot_cache/hc recall intuition qwen after-processor`
**Read the surrounding turns:** `/workspace/iris/hot_cache/hc show 8f602fd3 -g "go with my intuition" -C 4`   (or whole call: `hc show 8f602fd3`)
**Fastest raw form (5 ms):** `rg -i -F "phrase" /workspace/iris/hot_cache/segments`
`memory_search.py find ...` prints the hot-cache two-pass hits first, then the old summary/index (fact) hits. The fact path itself is unchanged.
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

## Search order and budget (2026-11-28, about 10:20 PM MST, call 77659293 load-in redesign)
- `hc recall`, `hc find2` and the shadow fast lane search the LAST 7 DAYS first (`recent:7d`), then widen to everything
  only if that finds nothing. `--days N` changes the first window (`--days 0` = everything at once).
- Each pull prints about 400-800 tokens (`--budget BYTES`, default 3,200 B) so it fits the turn; ask again with more words for more.
- Ranking, not deletion: within a pass, lines the fixed rules rate as decisions or open asks (core/importance.py, Iris's inference)
  rank above plain lines; nothing is ever dropped from the cache, and the tail has no size cap.
