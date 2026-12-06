# Android stage 1: text-only uplink (phone -> PC relay -> box)

Built Thursday, November 19, 2026, about 3:52 to 4:00 PM MST, after Drayden approved the PC-hosted route on
**TEXT ONLY**: no audio, no microphone, no speech recognition. Stage 2 and later are NOT started.
Undo = stop the two processes below and delete this folder. Nothing outside this folder was changed.

## Route (why the PC hosts it)
The box has no inbound address and only dials out over wss (audio-pipe README). So the PC hosts a relay:

```
phone (or mock)  --wss /up  (phone token)-->  PC pc_relay.py 127.0.0.1:8778 + cloudflared tunnel
box text_receiver.py  --wss /down (box token)-->  same relay (box dials OUT)  ->  out/<session>/lines.jsonl
```
The PC must stay on while a phone uses the link.

## Reused from the audio pipe (copied, never modified)
Bearer-token auth on the upgrade; hello -> welcome{last_seq} so the sender resends only newer items; strictly
increasing seq with duplicate drop at every hop; ping/pong every 5 s for clock offset and RTT; bye; the sealed
ntfy hand-off scheme (seal/unseal copied from `audio-pipe/pc-sender/pipe_common.py` into `textlink_common.py`,
separate key labels and topic); the box_watcher pattern (`box/text_watcher.py`); `--connect/--connect-file/
--exit-when-done` receiver modes; `out/<session>/lines.jsonl` + `frames.log`. websockets 17.4 is a copy of the
audio pipe's vendored package in `vendor/`. No pip installs.
**Not touched:** `/workspace/audio-pipe/**` (receiver.py, box_watcher.py, sender, launcher), capture scripts,
IrisCall, epicenter, HOT_START, memory files. No backups were needed because no existing file was edited.

## New
- Text frame (JSON): `{"type":"text","v":1,"session","track":"Phone","seq","sent_ms","text"(<=4000),"kind":"typed|scripted|asr"}`.
  Binary messages are refused on this link. `asr` is reserved for stage 2.
- Two tokens: the phone token only opens `/up`; the box token only opens `/down` (a lost phone can be revoked
  without touching the box channel). Both 64 hex chars, mode 600, never printed or logged.
- Relay keeps the last 2000 lines per phone session in memory, so lines sent while the box is offline are
  delivered when it connects. The phone keeps a 500-line resend window, so a relay restart loses nothing in it.
- lines.jsonl entry (times are ISO with -07:00, MST):
  `track, text, kind, session, seq, capture_start/capture_end (sender time on the box clock), sent_at (sender
  clock), relay_received_at, received_at, final_at, sent_to_received_ms, clock_offset_ms, phone_clock_offset_ms,
  via (relay|direct), source="text-uplink"`.

## Files
- `pc-staged/` (for the PC, STAGED ONLY, see `pc-staged/README_PC.md`): `pc_relay.py`, `textlink_common.py`,
  `text_relay_config.json`, `start_text_relay.bat`, `stop_text_relay.bat`, `cloudflared-named-tunnel.example.yml`,
  `token.txt`, `token_phone.txt`.
- `box/text_receiver.py` (server or dial-out), `box/text_watcher.py` (ntfy hand-off; NOT running), `box/token`.
- `mock/mock_phone_sender.py` (phone stand-in: `--text`, `--lines`, `--stdin`, `--drop-after`, `--dup-every`),
  `mock/token_phone.txt`, `mock/relay-run/` (box-only mock relay config, pid, log).
- `tests/test_uplink.py` (11 tests), `test-results/`, `out/<session>/`.

## Running now (box only, localhost)
- Mock relay: `pc-staged/pc_relay.py` on 127.0.0.1:8778 (pid in `mock/relay-run/relay.pid`, log `mock/relay-run/relay.log`).
- Box receiver dialing it: `box/text_receiver.py --connect ws://127.0.0.1:8778/down` (pid in `box/text_receiver.pid`,
  log `box/text_receiver.log`). ~28 MB RAM each.
- Send a line: `/usr/bin/python3 mock/mock_phone_sender.py --url ws://127.0.0.1:8778/up --text "hello"`
- Stop: `touch mock/relay-run/STOP` and `touch box/RECEIVER_OFF` (or kill the pids).

## Test results (4:00 PM MST)
- `python3 -m unittest discover -s tests`: 11/11 pass (valid token accepted; bad, missing and cross-tokens
  rejected 401; unknown path 404; resends deduped by seq within and across connections; ping/pong + clock
  offset; lines.jsonl shape and MST stamps; binary/oversize/negative-seq frames refused; offline buffering;
  relay restart + full resend with no duplicates; watcher launches the receiver from a LOCAL fake ntfy).
- End to end, mock sender -> relay -> box receiver, 50 lines with every 5th sent twice and one forced
  disconnect at line 25: 50/50 lines written, 50 unique, in order, 0 duplicates, all acked, 1 reconnect,
  0 resends needed; sender-to-box median 1 ms, p90 3 ms, max 155 ms (the forced reconnect). Localhost only,
  so these numbers say nothing about real internet latency.

## Open decisions / left before a real phone
1. Drayden approves copying `pc-staged/` to `C:\Users\<PC_USER>\GrokBot-CallCapture\text-uplink\` and starting the relay
   (separate cloudflared on port 8778; the audio pipe is untouched). Not done.
2. Address hand-off: a quick tunnel's URL changes on every start. Options: ntfy.sh sealed hand-off
   (**open decision under the no-third-party rule**; `publish_url_via_ntfy` is false), a named Cloudflare tunnel
   (stable URL, needs an account + domain), or reading the URL by hand each time.
3. Whose phone first: Drayden's own Android or Guest's A15 (needs Guest's consent).
4. A phone-side sender: a small sideloaded app or a Termux/Python script speaking this protocol
   (it must answer pings and wait for the welcome before sending).
5. Token provisioning to the phone (token_phone.txt) by a private route, plus revocation.
6. First real test over the internet (latency, reconnect over mobile data, PC sleep behaviour).

## Update 4:09 to 4:15 PM MST: sealed ntfy hand-off (approved by Drayden, call 6bf3be16, ~4:08 PM MST)
Approved for this link only: sealed payloads only, HMAC-derived topics, no plaintext URL/token ever posted.
Backups: `*.backup-2026-11-19-1609` (box), `*.backup-2026-11-19-1612` (PC folder).
- `pc_relay.py`: with `publish_url_via_ntfy: true` posts sealed `start` url+/down to the box topic AND sealed `start`
  url+/up to the phone topic (each sealed with its own token's keys), re-posts the phone one every 6 h
  (`phone_republish_hours`), sealed `stop` to both at shutdown; publish results logged (never URL/token).
  `--announce-url ws://127.0.0.1:<port>` is a tests-only hook.
- `textlink_common.py`: `unseal(..., max_age)` (box keeps 5 min; phone 13 h), `fetch_announcements()`, `current_start()`.
- `mock/mock_phone_sender.py --discover` (+ `--discover-poll`, `--rediscover-after`): polls the phone topic, follows
  the newest un-stopped start, re-discovers on stop/newer start or 3 failed connects.
- `PHONE_DISCOVERY.md`: exact spec for a real phone sender.
- Tests: 16/16 pass (5 new: both sealed messages + stop, wrong token/tamper/foreign post, selection rules,
  watcher + discovering mock end to end, re-discovery across a relay restart). `test-results/tests-2026-11-19-handoff.txt`.
- Deployed: PC config `publish_url_via_ntfy: true`; relay restarted 4:14 PM MST; box `text_watcher.py` running on
  real ntfy.sh (pid in `box/text_watcher.pid`, log `box/text_watcher.log`) and launched the receiver; old manual
  receiver and the idle local mock relay stopped. Real E2E (box mock --discover via ntfy.sh -> PC relay -> box):
  5/5 lines landed in order, no duplicates; 4 steady lines 138-157 ms sender-to-box, first 1151 ms (includes discovery + connect).

## Update 4:18 to 4:24 PM MST: startup/recovery scripts (Drayden, call 6bf3be16)
See `RECOVERY.md`. Box first: `box/recover_box_side.sh [--check]`; then PC: `recover_text_relay.bat [-Check|-Force]`
(copied to the PC folder, SHA-256 verified). No autostart registered. Tested: box `--check` and real run on the live
watcher (left alone, exit 0) plus a sandbox copy (start, idempotent re-run, off switch, give-up notice); PC `-Check`
only (healthy, exit 0, folder and relay unchanged).
