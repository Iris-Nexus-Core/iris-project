# audio-cortex (browser capture source, staged)

Created 2026-11-27 about 6:05 PM MST, Drayden, voice call 7af6abd8. Full note: `ai-memory/topics/Audio_Cortex_Browser_Capture.md`.

STAGED, NOT LIVE. Selector `config/audio_cortex.json`: active_source `pc_pipe`, browser_capture.enabled false, route_to_recognizer false.
The live PC pipe (receiver 18795, recognizer) is not touched by anything here. The public tunnel does not come up on this box (egress policy), so the page cannot be reached from the PC yet.

Run the tests (audio-enrich venv; node 24 for the JS suite):
    cd /workspace/iris/jobs/audio-cortex
    ../audio-enrich/.venv/bin/python -B -W ignore -m unittest discover -s tests -p "test_*.py" -t .
    node --test tests/test_web.js
    ../audio-enrich/.venv/bin/python -B -W ignore tests/e2e_browser.py     # real headless Chrome, fake mic, localhost

Pieces: capture_source.py (CaptureSource interface), browser_ingest.py (BrowserCaptureSource, SourceSelector), web/ (the page),
cortex_tunnel.py, open_page.py. Not part of this folder's work: owned-apps/ (another agent's draft).
