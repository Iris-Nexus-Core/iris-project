# Phase B Plan: Persistent PC Session (Component 2) and Chat Window Mechanics (Component 3)

**Prepared Friday, November 27, 2026, for Drayden. Plan only. Nothing in this plan has been installed or changed.**

**Approval gate.** Phase B touches Drayden's PC (<PC_HOSTNAME>). Nothing in it starts without Drayden's explicit OK, given for this plan. The heavy work is scheduled after the weekly-limit reset on Tuesday, December 1, 2026, 8:48 AM MST.

## Recommendation first
Driving the Grok Bot chat window with UI automation is fragile. Any app update can rename or move the controls it depends on, it is slow (it must wait for the reply to finish streaming), and automating the app's interface may conflict with its terms of use, which have not been checked. The direct xAI API (`XaiApiTransport`) is the cleaner long-term transport: no window, no session to keep alive, and full control of context. It does bill separately from the SuperGrok subscription. Phase B is worth doing only if Drayden wants the subscription route in the meantime.

## Component 2: always-logged-in session
**Approach.** Rely on the Grok Bot app's own persisted sign-in. Iris never handles a password.

What would be installed or changed on the PC, all under the <PC_USER> account, not the Iris admin account:
1. One folder: `C:\Users\<PC_USER>\IrisVoiceOwnership\` with a single Python helper script, `window_helper.py`, and its log file. The log records events and timings only, never message text, passwords or tokens.
2. One Python package in the existing IrisCapture virtual environment, or a separate one if Drayden prefers: `pywinauto` (Windows UI Automation). No other software.
3. One Task Scheduler entry, "Iris Window Helper", trigger "At log on of <PC_USER>", run as <PC_USER>, restart on failure. This is how it survives restarts and app updates.
4. Optional, only if Drayden chooses: Windows auto sign-in for <PC_USER>, so a reboot reaches the desktop unattended. That is Drayden's own Windows setting, made by him; Iris does not store or set his Windows password.

**Re-auth, hands-free where it is safe.**
- Normal case: the app keeps its own session across restarts. The helper checks every 60 seconds that the window shows the chat, not a sign-in screen.
- If the app is closed: the helper relaunches it and checks again.
- If the app asks for sign-in: the helper does not type anything. It raises a red alert to the box and to Drayden. If a credential is ever needed for an unattended re-auth, it would live only in Windows Credential Manager under <PC_USER>, entered by Drayden himself; it would never be in a file, a log, chat, or on the box.
- Two-factor codes and captchas always go to Drayden. No workaround.

## Component 3: chat window mechanics
1. Find the Grok Bot window by title and UI Automation id.
2. Send: put the packaged chat-window text on the clipboard, focus the input box, paste, press Enter, record the send time. Pasting avoids slow and error-prone keystroke typing.
3. Read: watch the conversation's UI Automation tree for a new assistant message after the send time; treat it as finished when its text is unchanged for about 1.5 seconds; time out after 60 seconds.
4. Return the text to the box over the existing sealed PC-helper channel; on the box, `GrokBotWindowTransport.send()` receives it and hands it to triage.
5. Isolation: use a dedicated conversation in the app so automated turns do not mix with Drayden's own chats.

## Risks
- Possible conflict with the app's terms of use. To be checked before building.
- Any automated turn uses the same weekly SuperGrok limit that runs Drayden's calls; heavy use can stop calls.
- The hosted app adds its own instructions, so Iris's curated context does not fully replace the default context on this route.

## Undo
Delete the scheduled task, delete `C:\Users\<PC_USER>\IrisVoiceOwnership\`, and `pip uninstall pywinauto`. Set `"transport": "mock"` in `/workspace/iris/config/voice_ownership.json`.

## Estimate
From the sketch: component 2, 1-3% of the remaining budget; component 3 by window, 3-8%; by API, 1-2%.
