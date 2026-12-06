# Phone discovery spec: how a phone finds the PC relay (Android stage 1, text only)

Approved by Drayden on call 6bf3be16, Thursday Nov 19, 2026, about 4:08 PM MST: the **sealed** ntfy.sh hand-off,
for this link only. No Cloudflare account, no domain. Reference code: `pc-staged/textlink_common.py`
(`topic`, `seal`, `unseal`, `fetch_announcements`, `current_start`) and `mock/mock_phone_sender.py --discover`.

## What the phone holds
Only the **phone token**: 64 lowercase hex characters (the contents of `token_phone.txt`, whitespace stripped).
It never leaves the phone except as the `Authorization: Bearer <token>` header on the relay's `/up` upgrade
(TLS via the tunnel). It is never sent to ntfy.sh. The box token is never on the phone.

## 1. Topic name
```
topic = "tl-" + hex( HMAC-SHA256(key = token as ASCII bytes, msg = b"text-uplink topic v1") )[:40]
```
(43 characters total). Each token has its own topic; the box topic and phone topic differ.

## 2. Fetch announcements (poll; no account)
```
GET https://ntfy.sh/<topic>/json?poll=1&since=12h
```
The response is newline-delimited JSON. Keep only lines with `"event":"message"`; the sealed payload is the
`message` string. (A live stream `GET /<topic>/json` without `poll=1` also works if the app prefers to stay
subscribed; same messages.) ntfy.sh keeps messages about 12 hours; the relay re-announces every 6 hours.

## 3. Unseal (all keys derived from the phone token)
```
ke = HMAC-SHA256(token, b"text-uplink enc v1")          # 32 bytes
km = HMAC-SHA256(token, b"text-uplink mac v1")          # 32 bytes
raw = base64url_decode(message)                         # padded urlsafe base64
reject if len(raw) < 33
nonce = raw[0:16]; ct = raw[16:-16]; tag = raw[-16:]
reject unless constant_time_equal(tag, HMAC-SHA256(km, nonce || ct)[0:16])
keystream = HMAC-SHA256(ke, nonce || be32(0)) || HMAC-SHA256(ke, nonce || be32(1)) || ...   (truncate to len(ct))
plaintext = ct XOR keystream                            # UTF-8 JSON
obj = json(plaintext); reject if not JSON
age = now_unix_seconds - obj.t; reject if age > 13*3600 or age < -120
```
Anything that fails is ignored silently (foreign, forged, tampered, or stale). Never follow an unverified URL.

## 4. Message shapes (after unsealing)
```
{"type":"start","url":"wss://<random>.trycloudflare.com/up","session":"relay-YYYYMMDD-HHMMSS","t":<unix s>}
{"type":"stop","session":"relay-YYYYMMDD-HHMMSS","t":<unix s>}
```
`session` matches `^[A-Za-z0-9_.-]{1,64}$`. `url` must start with `wss://` (reject anything else on a phone).

## 5. Pick the relay
Sort valid messages by `t`. The current relay is the newest `start` whose `session` has no `stop` with
`t >= start.t`. If none: the relay is down; poll again with backoff (1 s doubling to 15-60 s).

## 6. Connect and send (protocol unchanged from stage 1)
`wss` upgrade to `url` with `Authorization: Bearer <phone token>` -> send
`{"type":"hello","session":"<phone session id>","device":"...","tracks":["Phone"]}` -> answer every
`{"type":"ping","t0":X}` with `{"type":"pong","t0":X,"t1":<phone ms>}` -> wait for `welcome` ->
send `text` frames with `seq > welcome.last_seq.Phone` (see `textlink_common.py` header for the frame) ->
the relay acks each with `{"type":"ack","seq":N}`. Keep the last 500 lines for resend. `bye` to finish.

## 7. When to re-discover
- A `stop` for the current relay session appears, or a newer `start` appears (re-poll every ~15 s while
  connected, or keep a live subscription).
- 3 consecutive connection failures to the current URL (quick-tunnel URLs die when the relay restarts).
On re-discovery, reconnect with the **same phone session id**; the welcome's `last_seq` tells the phone
what to resend (a restarted relay starts at -1, so the phone resends its window; the box drops duplicates).

## Security notes
- ntfy.sh sees only the topic name and opaque ciphertext; no URL, token, or session in plaintext.
- Anyone without the phone token cannot read or forge announcements (HMAC tag); at worst they can post junk
  that is ignored, or flood the topic.
- Revoking a phone = replace `token_phone.txt` on the PC and restart the relay; the old token then cannot open
  `/up`, and its old topic receives no further announcements.
