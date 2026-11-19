# Text-uplink relay: PC files (STAGED ON THE BOX ONLY; nothing installed on the PC)

Target folder on the PC (new, beside the audio pipe, which is not touched):
`C:\Users\<PC_USER>\GrokBot-CallCapture\text-uplink\`

Copy these files there **only after Drayden approves**:
`pc_relay.py`, `textlink_common.py` (its sealing code is copied from the audio pipe's pipe_common.py, separate keys),
`text_relay_config.json`, `start_text_relay.bat`, `stop_text_relay.bat`, `token.txt` (box link), `token_phone.txt` (phone).
Optional: `cloudflared-named-tunnel.example.yml` (only if a named tunnel is approved).

Needs nothing new installed: Python 3.13 and websockets 17.4 are already on the PC (installed Nov 18 for the audio
pipe), and it reuses the existing `audio-pipe\cloudflared.exe` (path in `text_relay_config.json`) as a SEPARATE
cloudflared process on port 8778. The audio pipe's cloudflared (port 8767), launcher, sender, capture and IrisCall
are not touched, imported, stopped or restarted.

What it does: one loopback WebSocket server on 127.0.0.1:8778 with two paths.
`/up` = the phone (phone token); `/down` = the box's `text_receiver.py` dials out (box token).
Text lines are kept in memory (last 2000 per phone session) and forwarded to the box when it connects. Text only.

Start / stop (manual; no autostart):
- `start_text_relay.bat` -> starts a quick tunnel, writes `text_tunnel_url.txt` (wss://<random>.trycloudflare.com).
  Phone URL = that + `/up`; box URL = that + `/down`.
- `stop_text_relay.bat` -> writes STOP; the relay exits within 1 s and stops its own cloudflared only.
- The PC must stay on (and the relay running) for the phone to reach the box.

Quick-tunnel limitation: the URL changes every start, so the phone and box need it handed over each time
(ntfy hand-off = open decision; or a named tunnel = stable URL, needs a Cloudflare account; see the example yml).
