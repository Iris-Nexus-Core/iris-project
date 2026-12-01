"""PC side of the Iris voice loop (2026-12-01, Drayden t3322u-t3328u). Lives in
C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\audio-features\\ next to features_token.txt and pipe_control.py. Stdlib only.

  iris_box_call.py          start: (1) sealed "start" to the PC pipe helper = open call capture (mic -> pc_host 8790 ->
                            box ASR), the same path the box supervisor already uses; (2) sealed box-launch
                            ["app","loop"] -> the box opens the Grok Bot app and starts the voice loop.
                            Iris's voice comes back over the box's /play connection to pc_host and plays on the
                            Windows default output device (pc_host.py must be the 2026-12-01 version).
  iris_box_call.py stop     sealed "call_end" to the helper + box-launch ["stop"]."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_seal as LS    # noqa: E402
import pipe_control as PC   # noqa: E402

token = (HERE / "features_token.txt").read_text(encoding="utf-8").strip()
stop = sys.argv[1:] == ["stop"]
PC.publish_cmd(token, "call_end" if stop else "start", src="pc-launcher")
ok = LS.publish(token, {"type": "box-launch", "steps": ["stop"] if stop else ["app", "loop"]})
print(("Stopped" if stop else "Started") + (" (box told)" if ok else " (box NOT reached: ntfy refused)"))
