"""PC side of the Iris voice loop (2026-12-01, Drayden t3322u-t3328u). Lives in
C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\audio-features\\ next to features_token.txt and pipe_control.py. Stdlib only.

  iris_box_call.py          start: (1) open call capture (mic -> pc_host 8790 -> box ASR) and VERIFY mic frames are
                            really flowing (host_status.json: capturing, client linked, frames increasing). Not flowing:
                            ask the helper to start; still not: restart the IrisCapture app + call_end/start (fresh pass),
                            recheck; still not: print a clear error and do NOT start the box loop. (2) sealed box-launch
                            ["app","loop"]; the box then checks the same thing on its side (pipe_check.py: frames reach
                            the ASR), restarts its feeder once if needed, and starts voice_loop only if audio flows.
                            Iris's voice comes back over the box's /play connection to pc_host.
  iris_box_call.py stop     sealed "call_end" to the helper + box-launch ["stop"].
  Log: iris_box_call.log beside this file."""
import json, os, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_seal as LS    # noqa: E402
import pipe_control as PC   # noqa: E402

BASE = HERE.parent
HOST_STATUS = BASE / "audio-cortex-host" / "state" / "host_status.json"
CMD_FILE = HERE / "CORTEX_CMD"
LOGF = HERE / "iris_box_call.log"
NO_WINDOW = 0x08000000


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " | " + msg
    print(line, flush=True)
    try:
        with LOGF.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _host():
    try:
        return json.loads(HOST_STATUS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def mic_flowing(wait_s=2.0):
    a = _host(); time.sleep(wait_s); b = _host()
    ok = (time.time() - float(b.get("t") or 0) < 6 and b.get("capturing") and b.get("client_connected")
          and int(b.get("frames") or 0) > int(a.get("frames") or 0))
    return bool(ok), {"capturing": b.get("capturing"), "linked": b.get("client_connected"),
                      "frames": b.get("frames"), "last_frame_age_s": b.get("last_frame_age_s")}


def wait_flowing(seconds):
    t0 = time.time(); d = {}
    while time.time() - t0 < seconds:
        ok, d = mic_flowing()
        if ok:
            return True, d
        time.sleep(2)
    return False, d


def _cmd(word):
    CMD_FILE.write_text(word, encoding="utf-8")
    for _ in range(12):                      # the helper consumes the file within ~5 s
        time.sleep(1)
        if not CMD_FILE.exists():
            return True
    return False


def _kill_capture_app():
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'iris_capture_app.py run' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30)


def ensure_pc_mic():
    ok, d = mic_flowing()
    if ok:
        log(f"PC mic check: flowing {d}"); return True
    log(f"PC mic check: not flowing {d}; asking the helper to start capture")
    if not _cmd("start"):
        log("helper did not take the command (pipe_helper not running?); starting it")
        pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
        subprocess.Popen([str(pyw), "-B", str(HERE / "pipe_helper.py")], cwd=str(HERE), creationflags=NO_WINDOW,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(6)
    ok, d = wait_flowing(14)
    if ok:
        log(f"PC mic check: flowing after start {d}"); return True
    log(f"PC mic still not flowing {d}; restarting IrisCapture with a fresh pass (call_end, then start)")
    _kill_capture_app(); time.sleep(2)
    _cmd("call_end"); time.sleep(4); _cmd("start")
    ok, d = wait_flowing(30)
    log(f"PC mic check after restart: {'flowing' if ok else 'NOT flowing'} {d}")
    return ok


token = (HERE / "features_token.txt").read_text(encoding="utf-8").strip()
stop = sys.argv[1:] == ["stop"]
if stop:
    PC.publish_cmd(token, "call_end", src="pc-launcher")
    ok = LS.publish(token, {"type": "box-launch", "steps": ["stop"]})
    log("Stopped" + (" (box told)" if ok else " (box NOT reached: ntfy refused)"))
else:
    if not ensure_pc_mic():
        log("ERROR: the PC mic is not sending audio frames, even after a restart. The box loop was NOT started. "
            "Check the microphone / IrisCapture (iris-capture\\iris_capture.log) and try again.")
        time.sleep(25)                       # keep the window open so the message can be read
        sys.exit(2)
    ok = LS.publish(token, {"type": "box-launch", "steps": ["app", "loop"]})
    log("Started" + (" (box told; it checks the box side before starting the loop)" if ok else " (box NOT reached: ntfy refused)"))
